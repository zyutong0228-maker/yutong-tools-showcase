"""SenseVoice 识别小程序：由 transcribe.py 用装了 sherpa-onnx 的那个 Python 单独调用。

不依赖 wxc 其他代码。输入 16kHz 单声道 WAV，输出 JSON：{"segments": [{"start", "end", "text", "lang"}]}。
先用 silero 把长音频按停顿切成小段（每段不超过 20 秒），再逐段识别。
"""

import json
import sys
import wave

RATE = 16000


def main():
    wav_path, model_dir, vad_path, language, threads = sys.argv[1:6]
    import numpy as np
    import sherpa_onnx

    with wave.open(wav_path) as handle:
        samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    def make(lang):
        return sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=f"{model_dir}/model.int8.onnx", tokens=f"{model_dir}/tokens.txt",
            num_threads=int(threads), use_itn=True, language=lang)

    recognizer = make(language)
    clips = []
    config = sherpa_onnx.VadModelConfig()
    config.silero_vad.model = vad_path
    config.silero_vad.min_silence_duration = 0.3
    config.silero_vad.max_speech_duration = 20
    config.sample_rate = RATE
    vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=max(60, len(samples) // RATE + 60))
    window = config.silero_vad.window_size
    segments = []

    def drain():
        while not vad.empty():
            segment = vad.front
            stream = recognizer.create_stream()
            stream.accept_waveform(RATE, segment.samples)
            recognizer.decode_stream(stream)
            text = stream.result.text.strip()
            if text:
                clips.append(segment.samples)
                start = segment.start / RATE
                segments.append({
                    "start": round(start, 2),
                    "end": round(start + len(segment.samples) / RATE, 2),
                    "text": text,
                    "lang": str(getattr(stream.result, "lang", "") or "").strip("<|>"),
                })
            vad.pop()

    for index in range(0, len(samples) - window + 1, window):
        vad.accept_waveform(samples[index:index + window])
        drain()
    vad.flush()
    drain()
    # 很短的小段偶尔会被认成日语、韩语（乱码）。按整条视频的主要语言（粤语或普通话）重新识别这些段。
    if language == "auto":
        weight = {}
        for seg in segments:
            if seg["lang"] in ("yue", "zh"):
                weight[seg["lang"]] = weight.get(seg["lang"], 0) + len(seg["text"])
        if weight:
            main_lang = max(weight, key=weight.get)
            redo = [i for i, seg in enumerate(segments) if seg["lang"] in ("ja", "ko")]
            if redo:
                fixer = make(main_lang)
                for i in redo:
                    stream = fixer.create_stream()
                    stream.accept_waveform(RATE, clips[i])
                    fixer.decode_stream(stream)
                    segments[i]["text"] = stream.result.text.strip() or segments[i]["text"]
                    segments[i]["lang"] = main_lang
                    segments[i]["重认"] = True
    sys.stdout.write(json.dumps({"segments": segments, "seconds": len(samples) / RATE}, ensure_ascii=False))


if __name__ == "__main__":
    main()

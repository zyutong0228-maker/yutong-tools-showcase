// Realistic Chinese mock data for the workbench harness.
const BLOGGERS = [
  {username: "v2_demo_a@finder", nickname: "示例博主A", auth: "示例文化咨询有限公司", authKind: "organization", note: "1 号主号，小升初爆款多"},
  {username: "v2_demo_b@finder", nickname: "示例博主B", auth: "教育博主", authKind: "personal", note: "对照参考号"},
  {username: "v2_demo_c@finder", nickname: "示例教育号", auth: "示例教育科技有限公司", authKind: "organization", note: ""},
];
const TAGS = ["#广州小升初", "#小升初", "#升学规划", "#越秀", "#家长必看", "#民校摇号", "#天河", "#海珠"];
const DESCS = [
  "2026 年广州小升初民校摇号规则又变了！今年越秀、天河、海珠三区的民校报名时间集中在 5 月中旬，家长一定要提前准备好户籍、学籍和居住证明材料，错过报名窗口只能等公办派位。",
  "很多家长问我：孩子成绩中等，到底要不要冲民校？我把这几年带过的 300 多个家庭的真实结果整理了一遍，结论可能和你想的不一样，看完再决定也不迟。",
  "越秀区公办初中到底怎么分档？一张表看懂对口、大摇号、电脑派位的先后顺序，家里有五六年级孩子的建议先收藏，到时候不慌。",
  "升学规划不是报个补习班那么简单。从四年级开始就要考虑：综合素质评价、竞赛证书、英语 KET/PET 要不要考，这条视频一次讲清楚时间线。",
  "今天去了天河一所热门民校的开放日，现场人山人海。校长讲了三个重点，第三个很多家长都没注意到，直接影响面谈能不能过。",
  "海珠区家长注意！今年对口直升的政策有调整，部分小学的对口初中变了，赶紧去查一下你家孩子的学校在不在名单里。",
  "家长必看：小升初简历到底还有没有用？我问了五所民校的招生老师，答案出奇一致，评论区告诉我你家准备了没有。",
  "孩子六年级了还在犹豫报不报奥数？说一句大实话：现在广州民校面谈基本不考奥数原题，但思维题还是绕不开，怎么准备看这里。",
  "2026 年广州中考新政策解读：体育分值提高、物理实验纳入考核，这对现在读小学的孩子意味着什么？早规划早主动。",
  "越秀区民校摇号中签率出来了，最高的一所只有 8%，最低的也不到 30%。没摇中怎么办？三条退路帮你提前想好。",
  "很多家长把小升初想得太复杂，其实就三步：看户籍、定目标、留后路。这条视频我用 3 分钟讲完，建议转给家里人一起看。",
  "广州小升初择校，不要只看升学率！教学风格、通勤时间、孩子性格，这三样比排名更重要，我见过太多选错学校后悔的家庭。",
  "KET 到底要不要考？给广州五年级家长的一份时间表，从备考到出成绩一共 5 个月，报名窗口每年只有两次。",
  "民校面谈常见的 10 个问题，我整理成了一张清单，孩子提前演练两三遍，到现场就不会紧张。",
];
const TITLES = ["民校摇号新规", "成绩中等冲不冲民校", "越秀公办分档一张表", "", "热门民校开放日实录", "海珠对口直升有变", "简历还有没有用", "奥数还要不要学", "中考新政影响小学生", "摇号中签率出炉", "小升初三步走", "择校别只看升学率", "KET 时间表", "面谈 10 问"];
function pad(n) { return String(n).padStart(2, "0"); }
function makeRows(count, keywords, opts = {}) {
  const rows = [];
  for (let i = 0; i < count; i++) {
    const b = BLOGGERS[i % 3];
    const day = 30 - (i * 2) % 30;
    const month = day > 2 ? 11 : 12;
    const d = month === 11 ? day : (i % 2) + 1;
    const date = `2026-${month}-${pad(d)}`;
    const hh = pad(8 + (i * 3) % 13), mm = pad((i * 17) % 60);
    const tags = TAGS.slice(i % 3, (i % 3) + 5 + (i % 3));
    const desc = DESCS[i % DESCS.length] + " " + tags.join(" ");
    const kw = keywords ? keywords.filter((k, j) => (i + j) % 3 !== 2 || i % 4 === 0) : [];
    rows.push({
      id: `${opts.prefix || "kw"}${14000000000 + i * 7919}`,
      shortTitle: TITLES[i % TITLES.length],
      title: TITLES[i % TITLES.length],
      desc,
      tags: [],
      blogger: b.nickname,
      bloggerUsername: b.username,
      date,
      published: `${date}T${hh}:${mm}:00+08:00`,
      duration: [95, 182, 47, 263, 128, 21, 315, 74, 156, 58, 201, 89, 136, 240][i % 14],
      forward: [48210, 23900, 9870, 7650, 5432, 3980, 2671, 1984, 1520, 1203, 987, 640, 512, 388][i % 14],
      fav: [12400, 8800, 4320, 3100, 2900, 1800, 1500, 990, 860, 702, 455, 310, 280, 190][i % 14],
      like: [36500, 19800, 7600, 6200, 4800, 3300, 2100, 1700, 1300, 1100, 820, 560, 470, 300][i % 14],
      comment: [2310, 1890, 760, 540, 498, 312, 260, 188, 150, 98, 77, 54, 32, 18][i % 14],
      coverUrl: `/media/cover${i % 12}.png`,
      keywords: kw.length ? kw : (keywords ? [keywords[0]] : []),
    });
  }
  return rows;
}
const NOW = "2026-12-03T10:24:18+08:00";
const FOLDER = "关键词_广州小升初_20261203";
function file(name, i) { return `视频号素材/${BLOGGERS[i % 3].nickname}/${name}`; }
function baseTask(i, extra) {
  const r = makeRows(14, ["广州小升初"])[i];
  return Object.assign({
    taskKey: `${FOLDER}::${r.id}`, workId: r.id, title: r.shortTitle || "", desc: r.desc, blogger: r.blogger,
    date: r.date, published: r.published, duration: r.duration, forward: r.forward, fav: r.fav, like: r.like, comment: r.comment,
    radarFolder: FOLDER, coverUrl: r.coverUrl, mode: "script", updatedAt: `2026-12-0${1 + (i % 3)}T1${i % 10}:00:00+08:00`, files: {},
  }, extra);
}
function tasks(phase) {
  const done = (i, extra) => baseTask(i, Object.assign({
    step: "done", frameUrl: `/media/frame${i % 12}.png`, lang: "普通话",
    files: {"视频": file(`${i}.mp4`, i), "视频画面": file(`${i}.jpg`, i), "普通话稿": file(`${i}-普通话稿.txt`, i), "原始识别稿": file(`${i}-原始.txt`, i)},
  }, extra));
  const list = [
    baseTask(0, {step: "downloading", progress: 46, speedBps: 2.4e6}),
    baseTask(1, {step: "transcribing"}),
    baseTask(2, {step: "queued"}),
    baseTask(3, {step: "queued", mode: "video"}),
    baseTask(4, phase === "first"
      ? {step: "downloading", progress: 10}
      : {step: "failed", failedStep: "downloading", errorCode: "download_failed", error: "视频地址过期了，点「重试」会重新获取后再下"}),
    baseTask(13, {step: "interrupted", error: "助手退出，任务已取消"}),
    done(5),
    done(6, {lang: "粤语", files: {"视频": file("6.mp4", 6), "视频画面": file("6.jpg", 6), "普通话稿": file("6-普通话稿.txt", 6), "粤语逐字稿": file("6-粤语.txt", 6), "需人工核对": file("6-需人工核对.txt", 6)}, note: "含需人工核对项"}),
    done(7),
    done(8, {mode: "video", lang: "", files: {"视频": file("8.mp4", 8), "视频画面": file("8.jpg", 8)}}),
    done(9),
    baseTask(10, {step: "skipped", errorCode: "no_speech", frameUrl: "/media/frame10.png", files: {"视频": file("10.mp4", 10)}}),
    done(11),
  ];
  return list;
}
const TRANSCRIPT = "各位家长大家好，我是示例主播。今天跟大家聊一个很多人都在问的问题：2026 年广州小升初，民校摇号到底还值不值得报？\n\n先说结论：值得报，但要想清楚退路。今年越秀、天河、海珠三个区的热门民校，中签率普遍在百分之十到三十之间，也就是说十个孩子里面，可能只有一到三个能摇中。\n\n那没摇中怎么办？第一，公办派位不受影响，你原来对口的学校还在；第二，有些民校会有第二轮补录，要盯紧学校公众号；第三，提前了解几所口碑不错、但关注度没那么高的学校，作为保底。\n\n最后提醒一句，报名材料一定要提前准备：户口本、学籍证明、居住证明，缺一样都会耽误。觉得有用的话，转发给身边有五六年级孩子的家长，我们下期见。\n".repeat(2);
module.exports = {BLOGGERS, makeRows, tasks, TRANSCRIPT, NOW, FOLDER};

function teamPreselection() {
  const rows = makeRows(10, ["广州小升初"]);
  const states = [
    {uploadStatus: "ready", hasVideo: true, hasScript: true, taskStep: "done"},
    {uploadStatus: "processing", taskStep: "downloading", hasVideo: false, hasScript: false},
    {uploadStatus: "processing", taskStep: "polishing", hasVideo: true, hasScript: false},
    {uploadStatus: "uploading", hasVideo: true, hasScript: true, taskStep: "done"},
    {uploadStatus: "failed", failedStage: "upload", error: "公共电脑空间不够，请联系维护的人", hasVideo: true, hasScript: true, taskStep: "done"},
    {uploadStatus: "ready", hasVideo: true, hasScript: true, taskStep: "done"},
    {uploadStatus: "ready", hasVideo: true, hasScript: true, taskStep: "done"},
    {uploadStatus: "ready", hasVideo: true, hasScript: true, taskStep: "done"},
    {uploadStatus: "ready", hasVideo: false, hasScript: false, taskStep: ""},
  ];
  return rows.map((work, index) => ({
    owner: "同事A", work, radarFolder: index % 2 ? "博主池_20261203" : FOLDER,
    account: index % 2 ? "牛娃号" : "普娃号", title: "", note: "", failedStage: "", error: "", submissionId: "",
    addedAt: `2026-12-04T1${index}:00:00+08:00`, ...states[index],
  }));
}
function teamRecords() {
  const rows = makeRows(10, ["广州小升初"]);
  const specs = [
    {id: "sub-pending-a", submitter: "同事A", account: "普娃号", status: "pending"},
    {id: "sub-confirmed-a", submitter: "同事A", account: "牛娃号", status: "confirmed", decidedAt: NOW},
    {id: "sub-rejected-a", submitter: "同事A", account: "普娃号", status: "rejected", reason: "这周已经拍过同类题，先不重复。", decidedAt: NOW, videoExpired: true, videoExpiredReason: "领导已驳回", script: ""},
    {id: "sub-pending-b", submitter: "同事B", account: "牛娃号", status: "pending"},
    {id: "sub-other-b", submitter: "同事B", account: "普娃号", status: "confirmed", decidedAt: NOW},
  ];
  return specs.map((spec, index) => ({
    work: rows[index + 5], title: "", note: "", script: TRANSCRIPT,
    submittedAt: `2026-12-04T1${index}:20:00+08:00`, submittedTs: 1765000000 + index,
    reason: "", decidedAt: "", videoAvailable: !spec.videoExpired, hasCover: false,
    ...spec,
  }));
}
module.exports.teamPreselection = teamPreselection;
module.exports.teamRecords = teamRecords;

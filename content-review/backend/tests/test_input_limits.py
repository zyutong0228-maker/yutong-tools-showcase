"""A9: request size and range limits in the formal application mode (fictional data only)."""
import io
from unittest.mock import patch

import main
import ocr_extract
from application_test_support import ApplicationHttpCase


class UploadSizeLimitTests(ApplicationHttpCase):
    def _excel(self, size):
        return {'file': ('notes.xlsx', io.BytesIO(b'x' * size), 'application/octet-stream')}

    def test_excel_over_limit_is_rejected_before_parsing(self):
        with patch.object(main, 'MAX_EXCEL_BYTES', 1024):
            over = self.client.post('/api/import/excel/preview', data={'account_id': 1}, files=self._excel(1025))
            at_limit = self.client.post('/api/import/excel/preview', data={'account_id': 1}, files=self._excel(1024))
        self.assertEqual(over.status_code, 413, over.text)
        self.assertIn('10MB', over.json()['detail'])
        # Exactly at the limit is read and handed to the parser (which rejects the fake bytes differently).
        self.assertNotEqual(at_limit.status_code, 413, at_limit.text)

    def test_real_size_limit_is_ten_megabytes(self):
        self.assertEqual(main.MAX_EXCEL_BYTES, 10 * 1024 * 1024)
        self.assertEqual(main.MAX_OCR_IMAGE_BYTES, 10 * 1024 * 1024)
        response = self.client.post('/api/import/excel/preview', data={'account_id': 1}, files=self._excel(10 * 1024 * 1024 + 1))
        self.assertEqual(response.status_code, 413, response.text)

    def test_ocr_uploads_over_limit_are_rejected(self):
        with patch.object(ocr_extract, 'is_ocr_available', return_value=True), \
             patch.object(ocr_extract, 'extract_text_from_image', side_effect=AssertionError('must not run')), \
             patch.object(ocr_extract, 'extract_metrics_from_image', side_effect=AssertionError('must not run')), \
             patch.object(main, 'MAX_OCR_IMAGE_BYTES', 1024):
            for path in ('/api/ocr', '/api/ocr/text'):
                with self.subTest(path=path):
                    response = self.client.post(path, files={'file': ('s.png', io.BytesIO(b'x' * 1025), 'image/png')})
                    self.assertEqual(response.status_code, 413, response.text)



class NotesQueryLimitTests(ApplicationHttpCase):
    def test_limit_must_stay_between_1_and_5000(self):
        for limit in (-1, 0, 5001, 100000):
            with self.subTest(limit=limit):
                response = self.client.get('/api/notes', params={'limit': limit})
                self.assertEqual(response.status_code, 400, response.text)
        for limit in (1, 5000):
            with self.subTest(limit=limit):
                response = self.client.get('/api/notes', params={'limit': limit})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertLessEqual(len(response.json()['notes']), limit)


class ApiDocsExposureTests(ApplicationHttpCase):
    PATHS = ('/docs', '/redoc', '/openapi.json')

    def test_docs_are_closed_by_default_even_when_logged_in(self):
        anonymous = self.new_client()
        for client in (anonymous, self.client):
            for path in self.PATHS:
                with self.subTest(path=path):
                    self.assertEqual(client.get(path).status_code, 404)

    def test_docs_open_only_with_explicit_env(self):
        import os
        from fastapi.testclient import TestClient
        from main import create_app
        with patch.dict(os.environ, {'FUPAN_API_DOCS': 'true'}):
            app = create_app()
        with TestClient(app, base_url='http://127.0.0.1:8000') as client:
            self.assertEqual(client.get('/openapi.json').status_code, 200)


class OcrErrorMessageTests(ApplicationHttpCase):
    SECRET = '/Users/someone/private/path.db: internal failure'

    def test_screenshot_ocr_failure_hides_internal_details(self):
        boom = RuntimeError(self.SECRET)
        with patch.object(ocr_extract, 'is_ocr_available', return_value=True), \
             patch.object(ocr_extract, 'extract_text_from_image', side_effect=boom), \
             patch.object(ocr_extract, 'extract_metrics_from_image', side_effect=boom), \
             self.assertLogs('main', level='ERROR') as logs:
            for path in ('/api/ocr', '/api/ocr/text'):
                with self.subTest(path=path):
                    body = self.client.post(path, files={'file': ('s.png', io.BytesIO(b'png'), 'image/png')}).json()
                    self.assertEqual(body, {'ok': False, 'error': '识别失败，请换一张截图重试'})
        self.assertIn(self.SECRET, '\n'.join(logs.output))  # details still reach the server log

    def test_url_batch_ocr_failure_hides_internal_details(self):
        import ocr_url_fetch
        png = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000c8000000c8080600000000000000')
        with patch.object(ocr_extract, 'is_ocr_available', return_value=True), \
             patch.object(ocr_url_fetch, 'validate_image_url', side_effect=lambda url, include_code=False: (True, url, None, None)), \
             patch.object(ocr_url_fetch, 'fetch_image', return_value=(png, {}, None, None)), \
             patch.object(ocr_extract, 'extract_text_from_image', side_effect=RuntimeError(self.SECRET)), \
             self.assertLogs('ocr_url_fetch', level='ERROR'):
            result = ocr_url_fetch.process_url_batch(['https://sns-img-qc.xhscdn.com/fictional-test-image'])
        item = result['results'][0] if isinstance(result, dict) else result[0]
        self.assertEqual(item['error'], '识别失败，请换一张图片重试')
        self.assertNotIn(self.SECRET, str(result))

if __name__ == '__main__':
    import unittest
    unittest.main()

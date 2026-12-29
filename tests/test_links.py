import unittest

from douyin_extractor import share_url


class Links(unittest.TestCase):
    def test_share(self):
        self.assertEqual(share_url('复制打开 https://v.douyin.com/abc/ 分享'), 'https://v.douyin.com/abc/')
    def test_invalid(self):
        for value in ['https://douyin.com.evil.test/a', 'http://v.douyin.com/a', 'https://evil.test/a']:
            with self.assertRaises(ValueError):
                share_url(value)

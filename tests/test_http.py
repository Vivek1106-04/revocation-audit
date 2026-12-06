import unittest

from harness.adapters.http import encode_multipart


class MultipartTest(unittest.TestCase):
    def test_fields_precede_file_part(self):
        body, content_type = encode_multipart("file", "a.txt", b"DATA", {"agent_id": "ag1", "tool_resource": "context"})
        boundary = content_type.split("boundary=")[1]
        text = body.decode()
        self.assertIn('name="agent_id"\r\n\r\nag1\r\n', text)
        self.assertLess(text.index('name="tool_resource"'), text.index('filename="a.txt"'))
        self.assertTrue(text.endswith(f"--{boundary}--\r\n"))

    def test_without_fields_has_one_part(self):
        body, content_type = encode_multipart("file", "a.txt", b"DATA")
        self.assertEqual(body.decode().count(f"--{content_type.split('boundary=')[1]}\r\n"), 1)


if __name__ == "__main__":
    unittest.main()

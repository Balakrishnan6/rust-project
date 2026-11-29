import json
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from browser_bridge import BrowserBridge, validate_domain


class BrowserBridgeTests(unittest.TestCase):
    def test_domain_validation_rejects_full_urls(self):
        self.assertEqual(validate_domain("WWW.Example.com."), "www.example.com")
        with self.assertRaises(ValueError):
            validate_domain("https://example.com/search?q=private")
        with self.assertRaises(ValueError):
            validate_domain("not a domain")

    def test_extension_posts_domain_only_during_active_session(self):
        received = []
        bridge = BrowserBridge(lambda domain: received.append(domain) or True, port=0)
        bridge.start()
        try:
            url = "http://127.0.0.1:{}/events/domain".format(bridge.server.server_address[1])
            request = Request(
                url,
                data=json.dumps({"domain": "example.com"}).encode("utf-8"),
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Origin": "chrome-extension://test-extension",
                },
            )
            with urlopen(request) as response:
                self.assertEqual(response.status, 202)
            self.assertEqual(received, ["example.com"])
        finally:
            bridge.close()

    def test_rejects_full_url_payload_and_untrusted_origin(self):
        bridge = BrowserBridge(lambda _domain: True, port=0)
        bridge.start()
        try:
            url = "http://127.0.0.1:{}/events/domain".format(bridge.server.server_address[1])
            for payload, origin, expected_status in (
                ({"domain": "example.com/path"}, "chrome-extension://test", 400),
                ({"domain": "example.com"}, "https://example.com", 403),
            ):
                request = Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    method="POST",
                    headers={"Content-Type": "application/json", "Origin": origin},
                )
                with self.assertRaises(HTTPError) as error:
                    urlopen(request)
                self.assertEqual(error.exception.code, expected_status)
                if expected_status == 403:
                    self.assertIsNone(error.exception.headers.get("Access-Control-Allow-Origin"))
                error.exception.close()
        finally:
            bridge.close()


if __name__ == "__main__":
    unittest.main()

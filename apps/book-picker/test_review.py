"""tests for review generation and posting, with a mocked claude client and webhook."""

import pathlib
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx2

import main


def text_response(text, stop_reason="end_turn"):
    return SimpleNamespace(
        stop_reason=stop_reason,
        stop_details=None,
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
    )


def api_error(status, message):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request)
    cls = {429: anthropic.RateLimitError, 402: anthropic.PaymentRequiredError}.get(
        status, anthropic.APIStatusError
    )
    return cls(message, response=response, body=None)


class TestReviews(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        for name in ("Alpha", "Beta", "Gamma"):
            (self.root / name).mkdir()
            (self.root / name / f"{name.lower()}.epub").write_text("x")
        self.posts = []

        def fake_post(url, json, timeout):
            self.posts.append(json["content"])
            return SimpleNamespace(status_code=204, raise_for_status=lambda: None)

        self.client = mock.MagicMock()
        patches = [
            mock.patch.object(main, "ROOT_DIR", self.root),
            mock.patch.object(main, "WEBHOOK", "https://discord.invalid/hook"),
            mock.patch.object(main, "ANTHROPIC_API_KEY", "test-key"),
            mock.patch.object(main, "N_FILES", 3),
            mock.patch.object(main, "PATTERN", ""),
            mock.patch.object(main, "make_client", return_value=self.client),
            mock.patch.object(main.requests, "post", side_effect=fake_post),
            mock.patch.object(main.time, "sleep"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.root)

    def responses_by_book(self, by_stem):
        """side_effect that answers by which book's path is in the prompt."""

        def create(**kwargs):
            prompt = kwargs["messages"][0]["content"]
            for stem, result in by_stem.items():
                if f"{stem}.epub" in prompt:
                    if isinstance(result, Exception):
                        raise result
                    return result
            raise AssertionError(f"unexpected prompt: {prompt}")

        return create

    def test_happy_path_posts_all_reviews(self):
        self.client.beta.messages.create.side_effect = self.responses_by_book(
            {
                "alpha": text_response("alpha is mid. rating: 5/10"),
                "beta": text_response("beta goes hard. rating: 8/10"),
                "gamma": text_response("gamma, ngmi. rating: 3/10"),
            }
        )
        self.assertEqual(main.main(), 0)
        self.assertEqual(len(self.posts), 4)
        self.assertIn("3 random book picks incoming", self.posts[0])
        joined = "\n".join(self.posts[1:])
        self.assertIn("**beta**\n<https://example.com/Beta/beta.epub>\n> beta goes hard.", joined)
        kwargs = self.client.beta.messages.create.call_args.kwargs
        self.assertEqual(kwargs["model"], main.MODEL_NAME)
        self.assertNotIn("temperature", kwargs)
        self.assertNotIn("thinking", kwargs)

    def test_api_error_skips_book_and_fails_job(self):
        self.client.beta.messages.create.side_effect = self.responses_by_book(
            {
                "alpha": text_response("alpha is mid. rating: 5/10"),
                "beta": api_error(429, "Your credit balance is too low"),
                "gamma": text_response("gamma, ngmi. rating: 3/10"),
            }
        )
        self.assertEqual(main.main(), 1)
        self.assertEqual(len(self.posts), 3)  # intro + 2 reviews
        self.assertIn("2 random book picks incoming", self.posts[0])
        self.assertFalse(any("**beta**" in p for p in self.posts))

    def test_refusal_and_empty_output_count_as_failures(self):
        refusal = SimpleNamespace(
            stop_reason="refusal",
            stop_details=SimpleNamespace(category="general_harms"),
            content=[],
        )
        self.client.beta.messages.create.side_effect = self.responses_by_book(
            {
                "alpha": refusal,
                "beta": text_response("   "),
                "gamma": text_response("gamma, ngmi. rating: 3/10"),
            }
        )
        self.assertEqual(main.main(), 1)
        self.assertEqual(len(self.posts), 2)
        self.assertIn("**gamma**", self.posts[1])

    def test_all_failed_posts_nothing(self):
        self.client.beta.messages.create.side_effect = api_error(
            402, "Your prepayment credits are depleted"
        )
        self.assertEqual(main.main(), 1)
        self.assertEqual(self.posts, [])

    def test_failed_review_post_fails_job(self):
        self.client.beta.messages.create.return_value = text_response("ok. rating: 6/10")
        calls = []

        def flaky_post(url, json, timeout):
            calls.append(json["content"])
            if len(calls) == 2:
                raise main.requests.exceptions.ConnectionError("discord down")
            return SimpleNamespace(status_code=204, raise_for_status=lambda: None)

        with mock.patch.object(main.requests, "post", side_effect=flaky_post):
            self.assertEqual(main.main(), 1)
        self.assertEqual(len(calls), 4)


if __name__ == "__main__":
    unittest.main()

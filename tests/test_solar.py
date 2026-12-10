import unittest
from types import SimpleNamespace
from unittest.mock import patch

from solar import chat


class SolarTests(unittest.TestCase):
    def test_chat_invokes_upstage_with_existing_messages_and_options(self):
        messages = [
            {"role": "system", "content": "일본어 검색어로 번역해 주세요."},
            {"role": "user", "content": "수분 세럼"},
        ]
        with patch("solar.ChatUpstage") as client:
            client.return_value.invoke.return_value = SimpleNamespace(text='{"keyword":"保湿美容液"}')
            result = chat(messages, model="solar-test", temperature=0.1, max_tokens=300)

        client.assert_called_once_with(
            model="solar-test", base_url="https://api.upstage.ai/v1", temperature=0.1, max_tokens=300, max_retries=0,
        )
        client.return_value.invoke.assert_called_once_with(messages)
        self.assertEqual(result["choices"][0]["message"]["content"], '{"keyword":"保湿美容液"}')

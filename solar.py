"""LangChain을 통해 Upstage Solar를 호출합니다."""

from langchain_upstage import ChatUpstage

SOLAR_API_BASE_URL = "https://api.upstage.ai/v1"


def chat(messages, model="solar-mini-4-5", **settings):
    """대화 메시지를 보내고 기존 호출자가 사용하는 응답 구조로 본문을 돌려줍니다."""
    client = ChatUpstage(model=model, base_url=SOLAR_API_BASE_URL, max_retries=0, **settings)
    reply = client.invoke(messages).text
    if not reply.strip():
        raise ValueError("Solar 응답 본문이 비어 있습니다.")
    return {"choices": [{"message": {"content": reply}}]}

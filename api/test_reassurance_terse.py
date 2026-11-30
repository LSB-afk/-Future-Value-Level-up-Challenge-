"""개조식(명사형) 안심 단정도 필터에 걸리고, 일반 확인 문구는 통과하는지 확인한다."""
from agent_llm import reassurance_in

BLOCKED = ["안전함", "이 집은 깡통전세 아님", "계약해도 됨", "계약 가능.", "문제 없음", "안심 가능"]
ALLOWED = ["안전 여부 확인 필요", "계약 가능 여부 확인 필요", "깡통전세 위험 신호 2건", "안전장치 3종 확인 필요"]

for text in BLOCKED:
    assert reassurance_in(text), text
for text in ALLOWED:
    assert not reassurance_in(text), (text, reassurance_in(text))
print("terse reassurance filter test OK")

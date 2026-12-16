#!/usr/bin/env python3
"""Local tests for privacy_anonymizer.py without OpenWebUI.

Starts a fake OpenAI-compatible chat-completions server and exercises the
inlet/stream/outlet hooks the way OpenWebUI calls them.
"""

import asyncio
import copy
import importlib.util
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("privacy_anonymizer", HERE / "privacy_anonymizer.py")
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class FakeHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        server = self.server
        server.calls.append(payload)

        if server.mode == "reject_json_mode" and "response_format" in payload:
            self._send(400, {"error": {"message": "response_format not supported"}})
            return
        if server.mode == "http_500":
            self._send(500, {"error": {"message": "boom"}})
            return

        text = payload["messages"][-1]["content"]
        start = text.find("<text>")
        end = text.rfind("</text>")
        body = text[start + 6 : end].strip("\n") if start != -1 and end != -1 else text
        entities = server.responder(body)
        content = json.dumps(entities)
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": content}}]})

    def _send(self, status, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def start_server(responder):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
    server.calls = []
    server.mode = "ok"
    server.responder = responder
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def make_filter(server=None, **valves):
    flt = mod.Filter()
    if server is not None:
        flt.valves.anonymizer_url = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
    for key, value in valves.items():
        setattr(flt.valves, key, value)
    return flt


def sample_entities(text):
    result = {"PERSON": [], "ORGANIZATION": [], "ADDRESS": [], "ID": []}
    for person in ("Anna Müller", "Peter Schmidt"):
        if person in text:
            result["PERSON"].append(person)
    if "Muster GmbH" in text:
        result["ORGANIZATION"].append("Muster GmbH")
    for address in ("Hauptstraße 5", "50667 Köln"):
        if address in text:
            result["ADDRESS"].append(address)
    return result


async def test_regex_detection():
    text = (
        "Mail an anna.mueller@example.com, Tel. +49 30 1234567 oder 0221-123456, "
        "IBAN DE89 3704 0044 0532 0130 00 und DE00 1234 5678 9012 3456 78, "
        "Link https://intern.example.org/foo?x=1."
    )
    found = mod.Filter._regex_entities(text)
    assert "anna.mueller@example.com" in found["EMAIL"], found
    assert "+49 30 1234567" in found["PHONE"], found
    assert "0221-123456" in found["PHONE"], found
    assert "DE89 3704 0044 0532 0130 00" in found["IBAN"], found
    assert not any(i.startswith("DE00") for i in found["IBAN"]), found
    assert any(u.startswith("https://intern.example.org/foo") for u in found["URL"]), found


async def test_full_flow_and_stream():
    server = start_server(sample_entities)
    flt = make_filter(server)
    message_id = "msg-1"
    chat_id = "chat-1"
    user_text = (
        "Bitte schicke die Unterlagen an Anna Müller, Muster GmbH, Hauptstraße 5, 50667 Köln. "
        "E-Mail: anna.mueller@example.com, Telefon +49 30 1234567, IBAN DE89 3704 0044 0532 0130 00."
    )
    body = {
        "model": "gpt-x",
        "messages": [
            {"role": "system", "content": "Du bist ein hilfreicher Assistent."},
            {"role": "user", "content": user_text},
        ],
    }
    statuses = []

    async def emitter(event):
        statuses.append(event)

    await flt.inlet(body, __metadata__={"chat_id": chat_id}, __chat_id__=chat_id, __message_id__=message_id, __event_emitter__=emitter)

    anonymized = body["messages"][-1]["content"]
    for secret in ("Anna Müller", "Muster GmbH", "Hauptstraße 5", "50667 Köln", "anna.mueller@example.com", "+49 30 1234567", "DE89 3704 0044 0532 0130 00"):
        assert secret not in anonymized, f"not anonymized: {secret!r} in {anonymized!r}"
    for placeholder in ("[PERSON_1]", "[ORGANIZATION_1]", "[ADDRESS_1]", "[ADDRESS_2]", "[EMAIL_1]", "[PHONE_1]", "[IBAN_1]"):
        assert placeholder in anonymized, f"missing placeholder {placeholder}: {anonymized!r}"
    assert "placeholders" in body["messages"][0]["content"], body["messages"][0]
    assert statuses and "Anonymized" in statuses[0]["data"]["description"], statuses

    answer = (
        "Hallo [PERSON_1], die Mail an [EMAIL_1] ist raus. "
        "Grüße an [ORGANIZATION_1] in [ADDRESS_2]."
    )
    pieces = [
        "Hallo [PER",
        "SON_1], die Mail an [EMA",
        "IL_1] ist raus. Grüße an [ORGANIZATION",
        "_1] in [ADDRESS_2",
        "].",
    ]
    collected = ""
    for index, piece in enumerate(pieces):
        event = {
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": piece},
                    "finish_reason": "stop" if index == len(pieces) - 1 else None,
                }
            ]
        }
        out = await flt.stream(event, __metadata__={"chat_id": chat_id}, __chat_id__=chat_id, __message_id__=message_id)
        collected += out["choices"][0]["delta"].get("content") or ""

    expected = (
        "Hallo Anna Müller, die Mail an anna.mueller@example.com ist raus. "
        "Grüße an Muster GmbH in 50667 Köln."
    )
    assert collected == expected, f"\n got: {collected!r}\nwant: {expected!r}"
    assert not flt.sessions[list(flt.sessions)[0]]["pending"], "pending buffer not flushed"

    outlet_body = {
        "id": message_id,
        "chat_id": chat_id,
        "messages": [
            {"role": "user", "content": user_text},
            {"role": "assistant", "id": message_id, "content": "Antwort an [PERSON_1], [person 1] und [EMAIL_1]."},
        ],
    }
    await flt.outlet(outlet_body, __metadata__={"chat_id": chat_id})
    assert outlet_body["messages"][1]["content"] == "Antwort an Anna Müller, Anna Müller und anna.mueller@example.com."
    assert outlet_body["messages"][0]["content"] == user_text
    assert not flt.sessions, "session not cleaned up"
    server.shutdown()


async def test_outlet_restores_non_streaming():
    server = start_server(sample_entities)
    flt = make_filter(server)
    message_id = "msg-2"
    body = {"messages": [{"role": "user", "content": "Ruf Anna Müller an: anna.mueller@example.com"}]}
    await flt.inlet(body, __metadata__={}, __message_id__=message_id)
    assert "[PERSON_1]" in body["messages"][-1]["content"]
    assert "[EMAIL_1]" in body["messages"][-1]["content"]

    outlet_body = {
        "id": message_id,
        "messages": [
            {"role": "user", "content": "Ruf Anna Müller an: anna.mueller@example.com"},
            {"role": "assistant", "id": message_id, "content": "Ich habe [PERSON_1] unter [EMAIL_1] erreicht."},
        ],
    }
    await flt.outlet(outlet_body, __metadata__={})
    assert outlet_body["messages"][1]["content"] == "Ich habe Anna Müller unter anna.mueller@example.com erreicht."
    server.shutdown()


async def test_no_pii_untouched():
    server = start_server(lambda text: {"PERSON": [], "ORGANIZATION": [], "ADDRESS": [], "ID": []})
    flt = make_filter(server)
    body = {
        "messages": [
            {"role": "system", "content": "Sys"},
            {"role": "user", "content": "Erkläre mir bitte kurz, wie ein Binärbaum funktioniert."},
        ]
    }
    before = copy.deepcopy(body)
    await flt.inlet(body, __metadata__={}, __message_id__="msg-3")
    assert body == before, body
    assert len(flt.sessions) == 1
    state = next(iter(flt.sessions.values()))
    assert not state["mapping"]
    server.shutdown()


async def test_hallucinated_entity_ignored():
    server = start_server(lambda text: {"PERSON": ["Peter Schmidt", "Anna Müller"], "ORGANIZATION": [], "ADDRESS": [], "ID": []})
    flt = make_filter(server)
    body = {"messages": [{"role": "user", "content": "Hallo Anna Müller"}]}
    await flt.inlet(body, __metadata__={}, __message_id__="msg-4")
    assert body["messages"][-1]["content"] == "Hallo [PERSON_1]"
    assert "Peter" not in json.dumps(body, ensure_ascii=False)
    server.shutdown()


async def test_json_mode_fallback():
    server = start_server(sample_entities)
    server.mode = "reject_json_mode"
    flt = make_filter(server)
    body = {"messages": [{"role": "user", "content": "Hallo Anna Müller"}]}
    await flt.inlet(body, __metadata__={}, __message_id__="msg-5")
    assert body["messages"][-1]["content"] == "Hallo [PERSON_1]"
    assert len(server.calls) == 2, len(server.calls)
    assert "response_format" in server.calls[0] and "response_format" not in server.calls[1]
    server.shutdown()


async def test_error_modes():
    flt = make_filter(None, anonymizer_url="http://127.0.0.1:9/v1/chat/completions", timeout_seconds=2)
    body = {"messages": [{"role": "user", "content": "Hallo Anna Müller, Mail anna@example.com"}]}
    try:
        await flt.inlet(copy.deepcopy(body), __metadata__={}, __message_id__="msg-6")
        raise AssertionError("block mode should raise")
    except Exception as exc:
        assert "Anonymization failed" in str(exc), exc

    flt.valves.error_mode = "regex_only"
    body2 = copy.deepcopy(body)
    await flt.inlet(body2, __metadata__={}, __message_id__="msg-7")
    assert "anna@example.com" not in body2["messages"][-1]["content"]
    assert "[EMAIL_1]" in body2["messages"][-1]["content"]
    assert "Anna Müller" in body2["messages"][-1]["content"]
    flt.sessions.clear()

    flt.valves.error_mode = "passthrough"
    body3 = copy.deepcopy(body)
    await flt.inlet(body3, __metadata__={}, __message_id__="msg-8")
    assert body3 == body, body3


async def test_chunking_and_limits():
    server = start_server(lambda text: {"PERSON": ["Anna Müller"], "ORGANIZATION": [], "ADDRESS": [], "ID": []})
    flt = make_filter(server, max_chars_per_call=100)
    text = "\n".join(["Zeile mit Anna Müller und etwas Fülltext."] * 10)
    body = {"messages": [{"role": "user", "content": text}]}
    await flt.inlet(body, __metadata__={}, __message_id__="msg-9")
    assert len(server.calls) >= 3, len(server.calls)
    assert "Anna Müller" not in body["messages"][-1]["content"]
    server.shutdown()

    server2 = start_server(sample_entities)
    flt2 = make_filter(server2, max_chars_total=20)
    body2 = {"messages": [{"role": "user", "content": "Hallo Anna Müller, wie geht es dir heute?"}]}
    try:
        await flt2.inlet(body2, __metadata__={}, __message_id__="msg-10")
        raise AssertionError("limit should raise in block mode")
    except Exception as exc:
        assert "too long" in str(exc), exc
    server2.shutdown()


async def test_multimodal_content_and_entity_list():
    server = start_server(sample_entities)
    flt = make_filter(server)
    body = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Kontakt: Anna Müller"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            }
        ]
    }
    await flt.inlet(body, __metadata__={}, __message_id__="msg-11")
    parts = body["messages"][-1]["content"]
    assert parts[0]["text"] == "Kontakt: [PERSON_1]", parts
    assert parts[1]["type"] == "image_url"
    server.shutdown()


async def test_stream_pending_without_finish_reason():
    server = start_server(sample_entities)
    flt = make_filter(server)
    message_id = "msg-12"
    body = {"messages": [{"role": "user", "content": "Hallo Anna Müller"}]}
    await flt.inlet(body, __metadata__={}, __message_id__=message_id)
    event = {"choices": [{"index": 0, "delta": {"content": "Text [PER"}, "finish_reason": None}]}
    out = await flt.stream(event, __metadata__={}, __message_id__=message_id)
    emitted = out["choices"][0]["delta"]["content"]
    assert emitted == "Text ", emitted
    outlet_body = {"id": message_id, "messages": [{"role": "assistant", "id": message_id, "content": emitted}]}
    await flt.outlet(outlet_body, __metadata__={})
    assert outlet_body["messages"][0]["content"] == "Text [PER"
    server.shutdown()


async def test_request_hook_covers_rag_and_tool_results():
    server = start_server(sample_entities)
    flt = make_filter(server)
    mid = "msg-r1"
    body = {
        "messages": [
            {"role": "system", "content": "Du bist Assistent."},
            {"role": "user", "content": "Hallo Anna Müller"},
        ]
    }
    await flt.inlet(body, __metadata__={}, __message_id__=mid)
    assert body["messages"][1]["content"] == "Hallo [PERSON_1]", body["messages"]
    assert "placeholders" in body["messages"][0]["content"]
    assert len(server.calls) == 1, len(server.calls)

    # OpenWebUI adds RAG context (system) and a tool result (tool) after the inlet
    body["messages"].append(
        {"role": "system", "content": "RAG-Kontext: Vertrag von Peter Schmidt, peter.schmidt@example.com"}
    )
    body["messages"].append({"role": "tool", "content": "Kunde Anna Müller, Telefon 0221-123456"})
    await flt.request(body, __metadata__={}, __message_id__=mid)

    rag = body["messages"][2]["content"]
    tool = body["messages"][3]["content"]
    assert "Peter Schmidt" not in rag and "[PERSON_2]" in rag, rag
    assert "[EMAIL_1]" in rag, rag
    assert "[PERSON_1]" in tool and "[PHONE_1]" in tool, tool
    assert "Anna Müller" not in tool and "0221-123456" not in tool, tool
    assert body["messages"][1]["content"] == "Hallo [PERSON_1]"
    hint_count = sum(
        m.get("content", "").count("placeholders such as") for m in body["messages"] if isinstance(m.get("content"), str)
    )
    assert hint_count == 1, hint_count
    assert len(server.calls) == 2, len(server.calls)

    # A second request-hook call with unchanged content must not call the model again
    await flt.request(body, __metadata__={}, __message_id__=mid)
    assert len(server.calls) == 2, len(server.calls)

    event = {
        "choices": [
            {
                "index": 0,
                "delta": {"content": "Hallo [PERSON_1], [PERSON_2] hat [EMAIL_1], Rückruf [PHONE_1]."},
                "finish_reason": "stop",
            }
        ]
    }
    out = await flt.stream(event, __metadata__={}, __message_id__=mid)
    assert (
        out["choices"][0]["delta"]["content"]
        == "Hallo Anna Müller, Peter Schmidt hat peter.schmidt@example.com, Rückruf 0221-123456."
    ), out

    outlet_body = {
        "id": mid,
        "messages": [
            {"role": "user", "content": "Hallo Anna Müller"},
            {"role": "assistant", "id": mid, "content": "Antwort an [PERSON_2] und [EMAIL_1]."},
        ],
    }
    await flt.outlet(outlet_body, __metadata__={})
    assert outlet_body["messages"][1]["content"] == "Antwort an Peter Schmidt und peter.schmidt@example.com."
    assert not flt.sessions
    server.shutdown()


async def test_request_hook_without_inlet():
    server = start_server(sample_entities)
    flt = make_filter(server)
    mid = "msg-r2"
    body = {"messages": [{"role": "user", "content": "Mail an anna@example.com von Anna Müller"}]}
    await flt.request(body, __metadata__={}, __message_id__=mid)
    content = body["messages"][-1]["content"]
    assert "[EMAIL_1]" in content and "[PERSON_1]" in content, content
    event = {
        "choices": [
            {"index": 0, "delta": {"content": "An [PERSON_1] ([EMAIL_1])"}, "finish_reason": "stop"}
        ]
    }
    out = await flt.stream(event, __metadata__={}, __message_id__=mid)
    assert out["choices"][0]["delta"]["content"] == "An Anna Müller (anna@example.com)", out
    server.shutdown()


async def test_placeholder_guard():
    reverse = {"Kd 42": "[ID_1]", "ID": "[ID_2]"}
    pattern = mod.Filter._build_pattern(reverse)
    counts = {}
    out = mod.Filter._apply_reverse(pattern, reverse, "Ihre [ID_1] und ID", counts)
    assert out == "Ihre [ID_1] und [ID_2]", out
    assert counts == {"ID": 1}, counts


async def test_request_hook_limit_and_regex_fallback():
    server = start_server(sample_entities)
    flt = make_filter(server, max_chars_total=30)
    mid = "msg-r3"
    body = {"messages": [{"role": "user", "content": "Hallo"}]}
    await flt.inlet(body, __metadata__={}, __message_id__=mid)
    body["messages"].append({"role": "tool", "content": "RAG: " + "x" * 100 + " anna@example.com"})
    try:
        await flt.request(body, __metadata__={}, __message_id__=mid)
        raise AssertionError("limit should raise in block mode")
    except Exception as exc:
        assert "too long" in str(exc), exc

    flt.valves.error_mode = "regex_only"
    await flt.request(body, __metadata__={}, __message_id__=mid)
    tool = body["messages"][-1]["content"]
    assert "[EMAIL_1]" in tool and "anna@example.com" not in tool, tool
    server.shutdown()


async def test_request_hook_can_be_disabled():
    server = start_server(sample_entities)
    flt = make_filter(server, anonymize_request=False)
    mid = "msg-r4"
    body = {"messages": [{"role": "tool", "content": "Kunde Anna Müller, anna@example.com"}]}
    before = copy.deepcopy(body)
    await flt.request(body, __metadata__={}, __message_id__=mid)
    assert body == before, body
    server.shutdown()


async def test_debug_prompt_block_and_strip():
    server = start_server(sample_entities)
    flt = make_filter(server, debug_prompt=True)
    mid = "msg-dbg"
    chat_id = "chat-dbg"
    body = {
        "model": "gpt-x",
        "messages": [{"role": "user", "content": "Hallo Anna Müller, Mail anna@example.com"}],
    }
    await flt.inlet(body, __metadata__={"chat_id": chat_id}, __chat_id__=chat_id, __message_id__=mid)
    assert body["messages"][-1]["content"] == "Hallo [PERSON_1], Mail [EMAIL_1]", body["messages"]

    body["messages"].append({"role": "tool", "content": "Kunde Peter Schmidt"})
    await flt.request(body, __metadata__={"chat_id": chat_id}, __chat_id__=chat_id, __message_id__=mid)

    outlet_body = {
        "id": mid,
        "chat_id": chat_id,
        "messages": [
            {"role": "user", "content": "Hallo Anna Müller, Mail anna@example.com"},
            {"role": "assistant", "id": mid, "content": "Antwort an [PERSON_1] und [EMAIL_1]."},
        ],
    }
    await flt.outlet(outlet_body, __metadata__={"chat_id": chat_id})
    content = outlet_body["messages"][1]["content"]
    assert content.startswith("Antwort an Anna Müller und anna@example.com."), content
    assert "<details>" in content and "<summary>Anonymized prompt (debug)</summary>" in content, content
    start = content.index("```json\n") + len("```json\n")
    end = content.index("\n```", start)
    debug = json.loads(content[start:end])
    messages_json = json.dumps(debug["messages"], ensure_ascii=False)
    assert debug["model"] == "gpt-x", debug
    assert debug["mapping"]["[PERSON_1]"] == "Anna Müller", debug["mapping"]
    assert debug["mapping"]["[PERSON_2]"] == "Peter Schmidt", debug["mapping"]
    assert "[PERSON_1]" in messages_json and "[EMAIL_1]" in messages_json, messages_json
    assert "Anna Müller" not in messages_json and "Peter Schmidt" not in messages_json, messages_json
    assert "Kunde [PERSON_2]" in messages_json, messages_json
    assert not flt.sessions, flt.sessions

    # The debug block must be stripped from the history before the next request.
    body2 = {
        "messages": [
            {"role": "user", "content": "Hallo Anna Müller, Mail anna@example.com"},
            {"role": "assistant", "content": content},
            {"role": "user", "content": "Danke"},
        ]
    }
    await flt.inlet(body2, __metadata__={"chat_id": chat_id}, __chat_id__=chat_id, __message_id__="msg-dbg-2")
    sent = json.dumps(body2, ensure_ascii=False)
    assert "Anonymized prompt (debug)" not in sent, sent
    assert "```json" not in sent, sent
    assistant = next(m for m in body2["messages"] if m.get("role") == "assistant")
    assert assistant["content"] == "Antwort an [PERSON_1] und [EMAIL_1].", assistant
    server.shutdown()


async def test_outlet_output_items_debug_and_restore():
    server = start_server(sample_entities)
    flt = make_filter(server, debug_prompt=True)
    mid = "msg-out"
    body = {"messages": [{"role": "user", "content": "Hallo Anna Müller"}]}
    await flt.inlet(body, __metadata__={}, __message_id__=mid)

    outlet_body = {
        "id": mid,
        "messages": [
            {"role": "user", "content": "Hallo Anna Müller"},
            {
                "role": "assistant",
                "id": mid,
                "content": "Antwort an [PERSON_1].",
                "output": [
                    {
                        "type": "message",
                        "id": "out-1",
                        "status": "completed",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "Antwort an [PERSON_1]."}],
                    }
                ],
            },
        ],
    }
    await flt.outlet(outlet_body, __metadata__={})
    msg = outlet_body["messages"][1]
    assert msg["content"].startswith("Antwort an Anna Müller."), msg["content"]
    assert "<summary>Anonymized prompt (debug)</summary>" in msg["content"], msg["content"]
    out_text = msg["output"][0]["content"][0]["text"]
    assert out_text.startswith("Antwort an Anna Müller."), out_text
    assert "<summary>Anonymized prompt (debug)</summary>" in out_text, out_text
    assert "[PERSON_1]" in out_text, out_text
    server.shutdown()


async def test_ip_detection():
    text = (
        "Server 192.168.1.50, IPv6 2001:db8::1, Link http://10.0.0.5:8080/x, "
        "Zeit 12:30, MAC aa:bb:cc:dd:ee:ff."
    )
    found = mod.Filter._regex_entities(text)
    assert found["IP"] == {"192.168.1.50", "2001:db8::1"}, found
    assert any(u.startswith("http://10.0.0.5:8080/x") for u in found["URL"]), found
    assert "10.0.0.5" not in found["IP"], found
    assert "aa:bb:cc:dd:ee:ff" not in found["IP"], found

    server = start_server(sample_entities)
    flt = make_filter(server)
    body = {"messages": [{"role": "user", "content": text}]}
    await flt.inlet(body, __metadata__={}, __message_id__="msg-ip")
    content = body["messages"][-1]["content"]
    assert "192.168.1.50" not in content and "2001:db8::1" not in content, content
    assert "[IP_1]" in content and "[IP_2]" in content, content
    assert "[URL_1]" in content, content
    server.shutdown()


async def test_extended_regex_categories():
    text = (
        "Karte 4111 1111 1111 1111, ungültig 4111 1111 1111 1112. "
        "BIC: DEUTDEFFXXX, USt-IdNr.: DE123456789, Steuernummer: 12/345/67890. "
        "Kontonummer: 1234567890. Sozialversicherungsnummer: 12 123456 A 123. "
        "Personalausweis: L01X00T47. Kennzeichen K-AB 1234. MAC aa:bb:cc:dd:ee:ff. "
        "Koordinaten: 52.5200, 13.4050. Wallet 0x52908400098527886E0F7030069857D2E4169EE7. "
        "User @max_mustermann, Benutzername: m.mustermann. Telefon +49 30 1234567."
    )
    found = mod.Filter._regex_entities(text)
    assert found["CARD"] == {"4111 1111 1111 1111"}, found
    assert "4111 1111 1111 1112" not in found["CARD"], found
    assert found["BIC"] == {"DEUTDEFFXXX"}, found
    assert found["TAX_ID"] == {"DE123456789", "12/345/67890"}, found
    assert found["ACCOUNT"] == {"1234567890"}, found
    assert found["SSN"] == {"12 123456 A 123"}, found
    assert found["DOC_ID"] == {"L01X00T47"}, found
    assert found["PLATE"] == {"K-AB 1234"}, found
    assert found["MAC"] == {"aa:bb:cc:dd:ee:ff"}, found
    assert found["GEO"] == {"52.5200, 13.4050"}, found
    assert found["WALLET"] == {"0x52908400098527886E0F7030069857D2E4169EE7"}, found
    assert found["USER"] == {"@max_mustermann", "m.mustermann"}, found

    server = start_server(sample_entities)
    flt = make_filter(server)
    body = {"messages": [{"role": "user", "content": text}]}
    await flt.inlet(body, __metadata__={}, __message_id__="msg-ext-regex")
    content = body["messages"][-1]["content"]
    for secret in ("4111 1111 1111 1111", "DEUTDEFFXXX", "DE123456789", "12/345/67890", "1234567890", "12 123456 A 123", "L01X00T47", "K-AB 1234", "aa:bb:cc:dd:ee:ff", "52.5200, 13.4050", "0x52908400098527886E0F7030069857D2E4169EE7", "@max_mustermann", "m.mustermann"):
        assert secret not in content, f"not anonymized: {secret!r} in {content!r}"
    for placeholder in ("[CARD_1]", "[BIC_1]", "[TAX_ID_1]", "[TAX_ID_2]", "[ACCOUNT_1]", "[SSN_1]", "[DOC_ID_1]", "[PLATE_1]", "[MAC_1]", "[GEO_1]", "[WALLET_1]", "[USER_1]", "[USER_2]", "[PHONE_1]"):
        assert placeholder in content, f"missing {placeholder}: {content!r}"
    server.shutdown()


async def test_extended_llm_categories():
    def responder(text):
        result = {"PERSON": [], "ORGANIZATION": [], "ADDRESS": [], "ID": []}
        values = {
            "DOB": "12.03.1985",
            "NATIONALITY": "deutsch",
            "MARITAL": "verheiratet",
            "HEALTH": "Diabetes",
            "RELIGION": "katholisch",
            "POLITICAL": "CDU-Mitglied",
            "UNION": "ver.di",
            "SEXUAL": "homosexuell",
            "BIOMETRIC": "Fingerabdruck",
            "GENETIC": "BRCA1",
        }
        for key, value in values.items():
            if value in text:
                result[key] = [value]
        return result

    server = start_server(responder)
    flt = make_filter(server)
    text = (
        "Geboren am 12.03.1985, deutsch, verheiratet, katholisch, CDU-Mitglied, "
        "ver.di, homosexuell, Diabetes, Fingerabdruck, BRCA1."
    )
    body = {"messages": [{"role": "user", "content": text}]}
    await flt.inlet(body, __metadata__={}, __message_id__="msg-ext-llm")
    content = body["messages"][-1]["content"]
    for value in ("12.03.1985", "deutsch", "verheiratet", "katholisch", "CDU-Mitglied", "ver.di", "homosexuell", "Diabetes", "Fingerabdruck", "BRCA1"):
        assert value not in content, f"not anonymized: {value!r} in {content!r}"
    for placeholder in ("[DOB_1]", "[NATIONALITY_1]", "[MARITAL_1]", "[HEALTH_1]", "[RELIGION_1]", "[POLITICAL_1]", "[UNION_1]", "[SEXUAL_1]", "[BIOMETRIC_1]", "[GENETIC_1]"):
        assert placeholder in content, f"missing {placeholder}: {content!r}"
    server.shutdown()


async def test_secret_detection():
    text = (
        "Passwort: Geheim123!\n"
        "API_KEY=sk-proj-abcdefghijklmnopqrstuvwxyz123456\n"
        "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop\n"
        "postgres://user:secret@db.example.com:5432/app\n"
        "Server=db.example.com;Database=app;User Id=sa;Password=SuperSecret!;\n"
        "-----BEGIN PRIVATE KEY-----\n"
        "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7\n"
        "-----END PRIVATE KEY-----\n"
        "ghp_1234567890abcdefghijklmnopqrstuvwxyz\n"
        "AKIAIOSFODNN7EXAMPLE\n"
        'api_key = "abcd1234efgh"\n'
    )
    found = mod.Filter._regex_entities(text)
    secrets = found["SECRET"]
    for value in (
        "Geheim123!",
        "sk-proj-abcdefghijklmnopqrstuvwxyz123456",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
        "postgres://user:secret@db.example.com:5432/app",
        "Server=db.example.com;Database=app;User Id=sa;Password=SuperSecret!",
        "ghp_1234567890abcdefghijklmnopqrstuvwxyz",
        "AKIAIOSFODNN7EXAMPLE",
        "abcd1234efgh",
    ):
        assert value in secrets, f"missing secret {value!r}: {secrets}"
    assert any("PRIVATE KEY" in s for s in secrets), secrets

    server = start_server(sample_entities)
    flt = make_filter(server)
    body = {"messages": [{"role": "user", "content": text}]}
    await flt.inlet(body, __metadata__={}, __message_id__="msg-secret")
    content = body["messages"][-1]["content"]
    for value in (
        "Geheim123!",
        "sk-proj-abcdefghijklmnopqrstuvwxyz123456",
        "postgres://user:secret@db.example.com:5432/app",
        "Server=db.example.com;Database=app;User Id=sa;Password=SuperSecret!",
        "ghp_1234567890abcdefghijklmnopqrstuvwxyz",
        "AKIAIOSFODNN7EXAMPLE",
        "abcd1234efgh",
    ):
        assert value not in content, f"not anonymized: {value!r} in {content!r}"
    assert "[SECRET_1]" in content, content

    outlet_body = {
        "id": "msg-secret",
        "messages": [
            {"role": "user", "content": text},
            {"role": "assistant", "id": "msg-secret", "content": "Verstanden: [SECRET_1]"},
        ],
    }
    await flt.outlet(outlet_body, __metadata__={})
    assert outlet_body["messages"][1]["content"] == "Verstanden: Geheim123!"
    server.shutdown()


async def test_secret_llm_category():
    def responder(text):
        result = {"PERSON": [], "ORGANIZATION": [], "ADDRESS": [], "ID": []}
        if "Geheimwort" in text:
            result["SECRET"] = ["Geheimwort"]
        return result

    server = start_server(responder)
    flt = make_filter(server)
    body = {"messages": [{"role": "user", "content": "Das Passwort lautet Geheimwort."}]}
    await flt.inlet(body, __metadata__={}, __message_id__="msg-secret-llm")
    content = body["messages"][-1]["content"]
    assert "Geheimwort" not in content, content
    assert "[SECRET_1]" in content, content
    system_prompt = server.calls[0]["messages"][0]["content"]
    assert "- SECRET:" in system_prompt, system_prompt
    assert '"SECRET": []' in system_prompt, system_prompt
    server.shutdown()


async def main():
    tests = [
        test_regex_detection,
        test_full_flow_and_stream,
        test_outlet_restores_non_streaming,
        test_no_pii_untouched,
        test_hallucinated_entity_ignored,
        test_json_mode_fallback,
        test_error_modes,
        test_chunking_and_limits,
        test_multimodal_content_and_entity_list,
        test_stream_pending_without_finish_reason,
        test_request_hook_covers_rag_and_tool_results,
        test_request_hook_without_inlet,
        test_placeholder_guard,
        test_request_hook_limit_and_regex_fallback,
        test_request_hook_can_be_disabled,
        test_debug_prompt_block_and_strip,
        test_outlet_output_items_debug_and_restore,
        test_ip_detection,
        test_extended_regex_categories,
        test_extended_llm_categories,
        test_secret_detection,
        test_secret_llm_category,
    ]
    failed = 0
    for test in tests:
        started = time.time()
        try:
            await test()
            print(f"PASS {test.__name__} ({time.time() - started:.2f}s)")
        except Exception as exc:
            failed += 1
            print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} tests passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

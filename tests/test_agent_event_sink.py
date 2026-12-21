from app.agent_event_sink import AgentEventSink


def test_publish_copies_event_before_emitting():
    emitted = []
    sink = AgentEventSink(emitted.append)
    source = {"event": "progress", "status": "running"}
    sink.publish(source)
    source["status"] = "changed"
    assert emitted == [{"event": "progress", "status": "running"}]


def test_publish_file_uses_chat_file_event_shape():
    emitted = []
    sink = AgentEventSink(emitted.append)
    metadata = {"id": "file-1", "file_name": "report.txt"}
    sink.publish_file(metadata)
    assert emitted == [{"event": "files", "files": [metadata]}]


def test_publish_image_preserves_payload_and_limits_prompt():
    emitted = []
    sink = AgentEventSink(emitted.append)
    sink.publish_image("base64-data", "image/png", "p" * 2000, "image-model")
    assert emitted[0]["event"] == "image"
    assert emitted[0]["image_data"] == "base64-data"
    assert emitted[0]["mime_type"] == "image/png"
    assert len(emitted[0]["prompt"]) == 1800
    assert emitted[0]["model"] == "image-model"

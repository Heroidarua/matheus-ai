from app.api_reverse_engineer import analyze_har, generate_python_client


def make_har(entries):
    return {"log": {"entries": entries}}


def entry(method, url, status=200, mime="application/json"):
    return {
        "request": {"method": method, "url": url},
        "response": {"status": status, "content": {"mimeType": mime}},
        "_resourceType": "fetch",
    }


def test_analyze_har_groups_dynamic_ids_and_observed_query_names():
    report = analyze_har(make_har([
        entry("GET", "https://api.example.com/v1/users/123?limit=10&api_key=private", 200),
        entry("GET", "https://api.example.com/v1/users/456?limit=20&api_key=hidden", 304),
    ]))
    assert len(report["endpoints"]) == 1
    endpoint = report["endpoints"][0]
    assert endpoint["path"] == "/v1/users/{id}"
    assert endpoint["calls"] == 2
    assert endpoint["query_parameters"] == ["limit", "api_key"]
    assert "private" not in endpoint["sample_url"]
    assert report["openapi"]["openapi"] == "3.1.0"
    operation = report["openapi"]["paths"]["/v1/users/{id}"]["get"]
    assert operation["x-ada-request-body-schema-observed"] is False
    assert {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}} in operation["parameters"]


def test_analyze_har_preserves_observed_http_scheme():
    report = analyze_har(make_har([entry("GET", "http://api.example.com/v1/ping")]))
    assert report["openapi"]["servers"] == [{"url": "http://api.example.com"}]


def test_analyze_har_rejects_credentials_and_non_http_urls():
    report = analyze_har(make_har([
        entry("GET", "https://user:password@api.example.com/v1/items"),
        entry("GET", "file:///etc/passwd"),
        entry("GET", "javascript:alert(1)"),
    ]))
    assert report["endpoints"] == []
    assert report["warnings"]


def test_analyze_har_does_not_infer_missing_body_schema():
    report = analyze_har(make_har([entry("POST", "https://api.example.com/v1/items", 201)]))
    operation = report["openapi"]["paths"]["/v1/items"]["post"]
    assert "requestBody" not in operation
    assert operation["x-ada-request-body-schema-observed"] is False


def test_generate_client_is_inert_and_contains_no_captured_credentials():
    report = analyze_har(make_har([
        entry("GET", "https://api.example.com/v1/items?access_token=secret")
    ]))
    client = generate_python_client(report)
    assert "class ObservedAPIClient" in client
    assert "def get_v1_items_1" in client
    assert "secret" not in client
    assert "urlopen" in client
    compile(client, "generated_api_client.py", "exec")

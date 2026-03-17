def test_api_end_to_end_with_approval(client, runtime, workflow_engine):
    create_response = client.post(
        "/api/v1/workflows",
        headers={"Idempotency-Key": "integration-approval"},
        json={
            "request_text": (
                "Собери контекст по контролям отключения вендора от SSO, дай короткий ответ с цитатами "
                "и создай запрос на комплаенс-проверку, если нужной политики нет."
            ),
            "submitted_by": "integration.test",
            "metadata": {},
        },
    )
    assert create_response.status_code == 202
    workflow_id = create_response.json()["id"]

    workflow_engine.process_workflow(workflow_id)

    waiting_response = client.get(f"/api/v1/workflows/{workflow_id}")
    assert waiting_response.status_code == 200
    waiting_payload = waiting_response.json()
    assert waiting_payload["status"] == "waiting_for_approval"
    assert waiting_payload["approval_requests"][0]["status"] == "pending"

    approve_response = client.post(
        f"/api/v1/workflows/{workflow_id}/approve",
        json={"approved": True, "decided_by": "integration.approver", "note": "подтверждено"},
    )
    assert approve_response.status_code == 200

    workflow_engine.process_workflow(workflow_id)

    completed_response = client.get(f"/api/v1/workflows/{workflow_id}")
    assert completed_response.status_code == 200
    completed_payload = completed_response.json()
    assert completed_payload["status"] == "completed"
    assert completed_payload["answer"]["citations"]
    assert any(
        event["event_type"] == "workflow.completed" for event in completed_payload["events"]
    )

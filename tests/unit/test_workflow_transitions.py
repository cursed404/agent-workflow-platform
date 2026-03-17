def test_workflow_moves_to_waiting_for_approval_and_resumes(runtime, workflow_engine, workflow_lookup):
    workflow = runtime.workflow_service.create_workflow(
        request_text=(
            "Собери контекст по контролям отключения вендора от SSO и создай запрос на "
            "комплаенс-проверку, если нужной политики нет."
        ),
        submitted_by="unit.test",
        metadata={},
        idempotency_key="unit-approval",
    )

    workflow_engine.process_workflow(workflow.id)
    waiting = workflow_lookup(workflow.id)
    assert waiting.status == "waiting_for_approval"
    assert len(waiting.approval_requests) == 1

    runtime.workflow_service.approve_workflow(
        workflow_id=workflow.id,
        approved=True,
        decided_by="unit.approver",
        note="подтверждено в тесте",
    )
    workflow_engine.process_workflow(workflow.id)

    completed = workflow_lookup(workflow.id)
    assert completed.status == "completed"
    assert completed.answer is not None
    assert completed.answer.citations
    assert any(item.tool_name == "policy_review_request" for item in completed.tool_invocations)

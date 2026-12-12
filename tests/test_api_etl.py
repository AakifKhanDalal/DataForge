def test_end_to_end_upload_validate_etl_and_export(client):
    csv_content = (
        "customer_id,email,spend\n"
        "1,valid@example.com,500\n"
        "2,invalid-email,200\n"
        "3,ok@example.com,800\n"
    )
    upload_res = client.post(
        "/api/v1/datasets/upload",
        files=[("files", ("customers.csv", csv_content.encode("utf-8"), "text/csv"))],
    )
    assert upload_res.status_code == 200
    dataset_id = upload_res.json()["uploaded"][0]["id"]

    # Add email validation rule
    rule_res = client.post(
        "/api/v1/validation-rules",
        json={
            "dataset_id": dataset_id,
            "name": "Customer Email Check",
            "column_name": "email",
            "rule_type": "email",
            "rule_params": {},
        },
    )
    assert rule_res.status_code == 200

    # Execute ETL pipeline
    etl_res = client.post(
        "/api/v1/etl/run",
        json={
            "job_name": "Customer Load Test",
            "dataset_id": dataset_id,
            "drop_invalid_records": True,
        },
    )
    assert etl_res.status_code == 200
    job = etl_res.json()
    assert job["records_extracted"] == 3
    assert job["records_valid"] == 2
    assert job["records_invalid"] == 1
    assert job["records_loaded"] == 2

    # Export invalid records
    exp_res = client.post(
        "/api/v1/export",
        json={"dataset_id": dataset_id, "job_id": job["id"], "export_format": "json", "export_type": "invalid_records"},
    )
    assert exp_res.status_code == 200
    dl = client.get(exp_res.json()["download_url"])
    assert dl.status_code == 200
    assert "invalid-email" in dl.text
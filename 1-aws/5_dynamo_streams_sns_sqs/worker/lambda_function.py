import json


def lambda_handler(event, context):
    records = event["Records"]

    for record in records:
        # SQS body may be either an SNS envelope or the employee JSON directly.
        body = json.loads(record["body"])

        # SNS envelopes store the published payload in the "Message" field.
        # Direct messages are already the employee payload.
        message = body.get("Message", body)

        # SNS Message values are strings containing JSON; direct payloads are dicts.
        employee = json.loads(message) if isinstance(message, str) else message

        # Perform the IT task (this lab logs it instead of ordering hardware).
        print(
            f"IT task: prepare a laptop for {employee['name']} "
            f"({employee['emp_id']}, {employee['department']}, {employee['city']})"
        )

    # Returning successfully lets Lambda delete the processed SQS messages.
    return {"tasks_done": len(records)}
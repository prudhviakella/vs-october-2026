import json


def process_modify(event):
    # Process and log the item after it has been updated.
    print("modify:", event)


def process_insert(event):
    # Process and log the newly inserted item.
    print("insert:", event)


def process_delete(event):
    # Process and log the item as it appeared before deletion.
    print("delete:", event)


def lambda_handler(event, context):
    # Log the full event received by the Lambda function.
    print("event:", event)

    # Get the DynamoDB stream records from the event.
    records = event["Records"]

    # Process each record according to its event type.
    for record in records:
        event_type = record["eventName"]

        if event_type == "MODIFY":
            # Pass the updated item image to the modify handler.
            new_image = record["dynamodb"]["NewImage"]
            process_modify(new_image)

        elif event_type == "INSERT":
            # Pass the inserted item image to the insert handler.
            new_image = record["dynamodb"]["NewImage"]
            process_insert(new_image)

        elif event_type == "REMOVE":
            # Pass the item image from before deletion to the delete handler.
            old_image = record["dynamodb"]["OldImage"]
            process_delete(old_image)

    # Return a successful response after processing all records.
    return {
        "statusCode": 200,
        "body": json.dumps("Hello from Lambda!")
    }
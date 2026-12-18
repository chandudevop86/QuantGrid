"""Validate metadata retrieved directly from the trusted automation service.

This adapter does not fetch records or authenticate arbitrary supplied dictionaries.
Callers must retrieve the record directly, never from a PR comment.
"""


def recorded_review_run(task, *, reviewer_id, executive_chat_id):
    if not isinstance(task, dict) or task.get("id") != reviewer_id:
        return None
    if task.get("thread_mode") != "new_chat" or not executive_chat_id:
        return None
    details = task.get("run_details") or {}
    run = details.get("last_run") or {}
    result = details.get("latest_result") or {}
    if run.get("recorded_status") != "completed":
        return None
    if not run.get("id") or run["id"] != result.get("run_id"):
        return None
    if result.get("content_truncated") is not False or result.get("is_failure_message") is not False:
        return None
    chat = result.get("chat_ref") or {}
    if chat != run.get("chat_ref") or not chat.get("id") or chat["id"] == executive_chat_id:
        return None
    if not isinstance(result.get("content_text"), str) or not result["content_text"].strip():
        return None
    return {"run_id": run["id"], "chat_id": chat["id"], "content": result["content_text"]}

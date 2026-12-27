"""Optional paper storage.

Off by default, so the app matches its "papers are not kept" promise.
Set STORE_PAPERS=1 (plus BUCKET_NAME / GOOGLE_CLOUD_PROJECT) to keep copies in
a private Google Cloud Storage bucket. Objects are never made public.
"""
import os


def storage_enabled():
    return os.environ.get("STORE_PAPERS", "0") == "1" and bool(os.environ.get("BUCKET_NAME"))


def upload_file(source_file, destination_blob_name):
    """Uploads a file object to GCS and returns a gs:// path, or "" when storage is off."""
    if not storage_enabled():
        return ""
    from google.cloud import storage

    client = storage.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT"))
    bucket = client.bucket(os.environ["BUCKET_NAME"])
    blob = bucket.blob(destination_blob_name)
    source_file.seek(0)
    blob.upload_from_file(source_file)
    return f"gs://{bucket.name}/{destination_blob_name}"

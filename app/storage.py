
import os

from flask import current_app
from supabase import create_client


def get_storage_client():
    url = current_app.config.get("SUPABASE_URL")
    key = current_app.config.get("SUPABASE_SERVICE_ROLE_KEY")

    if not url and not key:
        return None

    if not url or not key:
        raise RuntimeError(
            "Both SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required."
        )

    return create_client(url, key)


def upload_attachment(stored_filename, uploaded_file):
    client = get_storage_client()

    if client:
        client.storage.from_(
            current_app.config["SUPABASE_BUCKET"]
        ).upload(
            path=stored_filename,
            file=uploaded_file.read(),
            file_options={
                "content-type": uploaded_file.mimetype
                or "application/octet-stream",
                "upsert": "false"
            }
        )
    else:
        upload_folder = current_app.config["UPLOAD_FOLDER"]
        os.makedirs(upload_folder, exist_ok=True)

        uploaded_file.save(
            os.path.join(upload_folder, stored_filename)
        )


def download_attachment(stored_filename):
    client = get_storage_client()

    if client:
        return client.storage.from_(
            current_app.config["SUPABASE_BUCKET"]
        ).download(stored_filename)

    return None


def delete_attachments(stored_filenames):
    if not stored_filenames:
        return

    client = get_storage_client()

    if client:
        client.storage.from_(
            current_app.config["SUPABASE_BUCKET"]
        ).remove(stored_filenames)
    else:
        upload_folder = current_app.config["UPLOAD_FOLDER"]

        for filename in stored_filenames:
            file_path = os.path.join(upload_folder, filename)

            if os.path.isfile(file_path):
                os.remove(file_path)

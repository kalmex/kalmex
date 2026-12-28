"""The private storage bucket of the business's work files (uploads, sources, made files): one name for every reader.

    from services.storage_bucket import BUCKET
    client.storage.from_(BUCKET).download('sources/' + workspace_id + '/' + sha256)
"""
BUCKET = 'kalmex-work-private'

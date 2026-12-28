-- kalmex:contract Nothing in Kalmex writes to the public media bucket any more, and every file it stores fits the limits below.
-- Every bucket gets a size limit and a list of file types, and nobody who is signed in may write into the public one: a
-- file there is served from Kalmex's own address, so a web page put there would run as Kalmex. What is already there
-- stays readable; the server's own key may still write.
-- The platform owns storage.buckets, so its rows are changed here and never the table itself. A bucket somebody makes by
-- hand later is not bounded by this file.
update storage.buckets b set file_size_limit = v.size, allowed_mime_types = v.types
from (values
 ('kalmex-voice-recordings',1048576,array['application/octet-stream','audio/pcm','audio/mpeg']),
 ('kalmex-learning-private',10485760,array['application/json','application/pdf','text/plain','image/png','image/jpeg']),
 ('kalmex-work-private',12582912,array['application/json','application/pdf','text/plain','text/csv','image/jpeg','image/png','image/webp','audio/mpeg','audio/wav','audio/ogg','video/mp4']),
 ('instagram-uploads',52428800,array['image/jpeg','image/png','video/mp4'])) as v(id,size,types)
where b.id = v.id;
update storage.buckets set file_size_limit = least(greatest(coalesce(file_size_limit, 10485760),1),52428800),
  allowed_mime_types = coalesce(allowed_mime_types,
    array['application/json','application/pdf','text/plain','text/csv','image/jpeg','image/png','image/webp','audio/mpeg','audio/wav','audio/ogg','video/mp4'])
where id not in ('kalmex-voice-recordings','kalmex-learning-private','kalmex-work-private','instagram-uploads');
-- These rules come on top of the ones that hold a file to its business; reading is unchanged.
create policy security_public_upload_insert on storage.objects as restrictive for insert to authenticated
  with check (bucket_id <> 'instagram-uploads');
create policy security_public_upload_update on storage.objects as restrictive for update to authenticated
  using (bucket_id <> 'instagram-uploads') with check (bucket_id <> 'instagram-uploads');
create policy security_public_upload_delete on storage.objects as restrictive for delete to authenticated
  using (bucket_id <> 'instagram-uploads');

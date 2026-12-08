# Meta publish (Notification Sonore): Facebook Page + Instagram

- `jobs/*.json`: one file per post, on branch main. Format: top of `publish.py`. Workflow: `.github/workflows/meta-publish.yml`.
- `results/*.json`: written by the workflow (post id, link, state, or the error). A job with a result is never sent again.
  To resend a job in error: delete its result file.
- `staging/*.json`: ready jobs NOT sent. Move one to `jobs/` to send it.
- Facebook: scheduled at Facebook as soon as the job is seen (10 min to 29 days ahead).
- Instagram: no scheduling in the API. The workflow runs every 30 min (:05 and :35) and publishes the
  Instagram jobs due in the next 40 min at their exact time (with the first comment, if any).
- `publish_at` is UTC (Paris 18:30 = 17:30Z in winter, 16:30Z in summer).
- Secret: `META_PUBLISH_TOKEN_NS` (Page token of Notification Sonore, Meta app "Channel Publisher", never expires).
  Each run checks that the token's Page is linked to @notification_sonore.
- TikTok stays on Metricool. YouTube: `.github/publish/`.

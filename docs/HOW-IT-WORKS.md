# How it works

One public video link in, one video in the iPhone's Photos. Full quality, sound, no advertising, no account.

- `index.html`: the page. X links are looked up through `api.fxtwitter.com` and fetched right in it; every other link starts the Shortcut.
- `Drop.shortcut`: for the share menu. It hands the link to the free app [a-Shell](https://apps.apple.com/app/id1473805438).
- `drop.py`: runs in a-Shell on the phone itself. It gets yt-dlp from PyPI (checked against the published checksum), yt-dlp fetches the video, a-Shell's ffmpeg makes it fit for Photos, PhotoKit saves it. Meanwhile a-Shell shows `index.html`, fed over 127.0.0.1.

Tests: `python3 -m unittest discover -s tests`
Shortcut: `python3 make_shortcut.py`, then on a Mac `shortcuts sign --mode anyone --input Drop-unsigned.shortcut --output Drop.shortcut`

Only for video that anybody can watch without signing in, and that you may save. No copy protection, sign-in or bot check is worked around.
Other people's work in here: see [`THIRD-PARTY.md`](../THIRD-PARTY.md).

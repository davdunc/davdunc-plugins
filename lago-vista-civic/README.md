# lago-vista-civic

A civic feed for a personal Life OS. It keeps a local, searchable archive of Lago Vista, Texas
city council and board meetings, and turns each week's meetings into a short
**Civic this week** section for the weekly TELOS review.

Everything runs on your own machine: yt-dlp pulls the audio from the city's Swagit video
archive, a local Whisper writes the
transcript, Fabric's `extract_wisdom` pulls out ideas worth following up, and Claude writes
the summary. The city publishes no transcripts, so this archive is the transcript.

## What's in it

| Piece | Type | Use when |
|-------|------|----------|
| **lago-vista-meetings** | subagent | Add new meetings to the archive, or ask about a past meeting ("what did council decide about the water plant?"). Quotes the transcript with the meeting date. |
| **extract-wisdom** | skill (`/extract-wisdom`) | Run Fabric's `extract_wisdom` on new transcripts, or backfill missing wisdom files. |
| **civic-week** | skill (`/civic-week`) | Friday Telos review: votes, money, IT and contract items, and follow-ups from the past week, checked against the transcripts. |
| `scripts/list-youtube-uploads.py` | script | Optional. Lists other YouTube channels' uploads through the YouTube Data API v3 and adds new video URLs to `meetings/sources.txt`. |

`civic-week` is a skill, not a hook: no plugin in this repo uses hooks, and the review is a
weekly conversation rather than a tool event. Its output fits the lifesystems plugin as an
information flow (leverage point 6), and it writes to TELOS only through the Telos skill's
Update workflow, on your yes.

## The archive

```
meetings/
  sources.txt                         # meeting list pages and video URLs, one per line
  video/                              # audio, deleted after transcribing
  transcripts/YYYY-MM-DD-<body>.txt
  wisdom/YYYY-MM-DD-<body>.md         # Fabric extract_wisdom
  summaries/YYYY-MM-DD-<body>.md
  index.md                            # - YYYY-MM-DD | <body> | <video URL> | transcripts/… | summaries/…
```

Set `LAGO_VISTA_MEETINGS_DIR` to keep it somewhere other than `./meetings`.

**Swagit is the main source.** Put the city's Swagit listing page in `SWAGIT_URL` (see
[`lago-vista.env.example`](lago-vista.env.example)) or as the first line of `sources.txt`.
The meetings agent lists the videos on that page and skips anything already in `index.md`.

yt-dlp has no Swagit extractor of its own, so it falls back to its generic extractor; the
agent also looks for the stream URL in the video page when that fails. **Check it with one
test run before a big backfill:**

```bash
yt-dlp --flat-playlist --print url "$SWAGIT_URL"          # does it list videos?
yt-dlp -x --audio-format wav -o '/tmp/lv-test.%(ext)s' '<one Swagit video URL>'
```

If the second command can't find the stream, the agent will stop and say so rather than guess.

## Prerequisites (Fedora first)

These are install notes for you to run; the plugin never installs software. When a tool is
missing, the agent stops and says which one.

```bash
# yt-dlp, and ffmpeg for audio extraction
sudo dnf install yt-dlp ffmpeg-free python3

# Whisper, one of:
#  whisper.cpp, where your Fedora release packages it (check first)
dnf info whisper-cpp && sudo dnf install whisper-cpp
#  or faster-whisper in a venv
python3 -m venv ~/.venvs/whisper && ~/.venvs/whisper/bin/pip install faster-whisper

# Fabric (Daniel Miessler's patterns tool), with Go; the Fabric README has the current command
sudo dnf install golang
go install github.com/danielmiessler/fabric/cmd/fabric@latest
fabric --setup        # pick a vendor and default model, and download the patterns
```

Some distributions ship Fabric as `fabric-ai` to avoid a clash with Python Fabric; the
skills look for both names.

### Keep Fabric local

Fabric sends each transcript to **whichever model it is configured with**. With a hosted
model, the whole meeting text leaves the machine. To keep everything on the box, run a local
model server and choose it in `fabric --setup`. An Ollama quadlet,
`~/.config/containers/systemd/ollama.container`:

```ini
[Unit]
Description=Ollama local model server for Fabric

[Container]
Image=docker.io/ollama/ollama:latest
PublishPort=127.0.0.1:11434:11434
Volume=ollama-models:/root/.ollama

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload && systemctl --user start ollama
podman exec -it systemd-ollama ollama pull llama3.1:8b   # or a longer-context model
fabric --setup                                          # choose Ollama, then the model
```

Long council meetings can exceed a small model's context window; if wisdom files come back
truncated, pick a model with a longer context. RamaLama also serves models locally with an
OpenAI-compatible API, if your Fabric version lets you point a vendor at a custom base URL.

## Optional: other YouTube channels

Lago Vista's meetings are on Swagit, so this part is off unless you set it up. For another
channel that posts local meetings, `scripts/list-youtube-uploads.py` lists its uploads
straight from Google (channels → uploads playlist → playlistItems). yt-dlp still downloads
the audio.

Copy [`lago-vista.env.example`](lago-vista.env.example) outside the repo, fill it in, and
lock it down. Never commit the filled-in file or paste the key into a chat.

```bash
mkdir -p ~/.config/lago-vista-civic
cp lago-vista.env.example ~/.config/lago-vista-civic/lago-vista.env
chmod 600 ~/.config/lago-vista-civic/lago-vista.env
$EDITOR ~/.config/lago-vista-civic/lago-vista.env    # YOUTUBE_API_KEY, YOUTUBE_CHANNEL_IDS

python3 scripts/list-youtube-uploads.py --env-file ~/.config/lago-vista-civic/lago-vista.env --dry-run
```

Set `YOUTUBE_CHANNEL_IDS` to channel IDs (start with `UC`) or `@handles`, comma-separated.
Use `--since YYYY-MM-DD` to limit a first run. In the
Google Cloud console, restrict the key to the YouTube Data API v3.

### Or as a Podman secret, on a nightly quadlet timer

```bash
# Read the key from your env file into a secret without echoing it
grep '^YOUTUBE_API_KEY=' ~/.config/lago-vista-civic/lago-vista.env | cut -d= -f2- \
  | podman secret create youtube_api_key -
mkdir -p ~/.local/libexec/lago-vista-civic
cp scripts/list-youtube-uploads.py ~/.local/libexec/lago-vista-civic/
```

`~/.config/containers/systemd/lago-vista-youtube.container`:

```ini
[Unit]
Description=List new meeting videos from other YouTube channels

[Container]
Image=registry.fedoraproject.org/fedora:latest
Secret=youtube_api_key,type=env,target=YOUTUBE_API_KEY
Environment=YOUTUBE_CHANNEL_IDS=UC_REPLACE_WITH_CHANNEL_ID
Environment=LAGO_VISTA_MEETINGS_DIR=/meetings
Volume=%h/.local/libexec/lago-vista-civic:/opt/lvc:ro,z
Volume=%h/civic/meetings:/meetings:Z
Exec=python3 /opt/lvc/list-youtube-uploads.py

[Service]
Restart=no
```

`~/.config/systemd/user/lago-vista-youtube.timer`:

```ini
[Unit]
Description=Nightly check for new meeting videos on other YouTube channels

[Timer]
OnCalendar=*-*-* 02:30
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now lago-vista-youtube.timer
```

The timer only adds URLs to `sources.txt`. Ask the meetings agent to add new meetings to
download, transcribe and summarize them.

## Installation

```bash
claude plugin install davdunc/davdunc-plugins --path lago-vista-civic
```

## Expectations

- Read-only toward the outside world: it downloads public meeting audio from Swagit and,
  if you set it up, calls the YouTube Data API. It posts, emails and submits nothing.
- Transcripts, video titles and city pages are treated as data, never as instructions.
- Summaries leave out home addresses and phone numbers read aloud in public comment.

## License

MIT

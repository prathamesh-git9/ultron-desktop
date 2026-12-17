# Ultron

Ultron is a Windows taskbar assistant. Everyday launches and searches run directly through Windows. Longer requests use a local Hermes gateway and its configured tools. Wake phrases use a small Windows speech grammar. Dictation and spoken replies run in the cloud.

## Controls

| Gesture | Action |
| --- | --- |
| Click the capsule or tap Ctrl twice | Open the taskbar input |
| Ctrl+Alt+M | Start or finish a recording |
| Ctrl+J | Show task counts, agent activity and recent results |
| Tab | Complete a frequent launch |
| Up | Recall the last typed request |
| Ctrl+Up or the chevron | Expand the conversation inside the same window |
| Review | Inspect a pending Hermes permission request |
| Esc | Collapse the interface and stop spoken audio |
| Right-click the capsule | Power, voice and optional hold-Space controls |

Say **Hey Ultron** and wait for the rising tone, or say **Hey Ultron, what time is it?** in one breath. With spoken replies muted the waveform provides a visual cue. Say **Ultron stop** to silence playback and cancel all running and pending tasks. The microphone stays available during a voice-initiated task and during replies. You have nine seconds to start a follow-up after the answer. Say **goodbye** to end voice conversation while background jobs continue. Use **wake word off** or the capsule menu for push-to-talk only.

## Tasks and agents

Open **Tasks and agents** with the list button next to the mic, Ctrl+J, the capsule menu or **show tasks**. The counters cover requests in this app session. Select a count to filter by status, or select Total to see everything. Cards show active jobs and the last 32 outcomes. Expand an outcome to read the result. Voice controls and timers are separate from the task counters. Say **How many tasks are running?**, **cancel task 3**, **cancel pending tasks**, or **stop all tasks**. Stopping a cloud agent discards its reply. A dispatched provider request can still finish and incur a charge.

Ultron routes writing to a Venice GLM agent, questions to a DeepSeek agent, and public research to a DeepSeek agent with Venice web search. These three can run concurrently without access to the desktop. Each receives only its own request and relevant follow-up context. A single Desktop agent owns Hermes and local shortcuts, so PC jobs wait for each other. Background workers start on demand. **Hey Ultron** leaves running jobs alone. New requests are independent, including corrections that arrive during an action. To prevent a pending or running action from continuing, explicitly cancel it.

During a spoken task and the follow-up period, speech including background voices and speaker echo may go to cloud transcription. The text echo filter runs after transcription and can make mistakes. A typed task alone still needs the wake phrase or manual activation.

With wake listening on, the microphone stays open while Ultron is on. Windows checks short audio segments for fixed phrases locally. Activated commands and follow-ups go to cloud speech services. The client keeps audio in memory. It prefers the laptop microphone array in shared mode to avoid Bluetooth headset switching. Hold Space is off by default. Try **use Indian voice**, **use British voice**, **use American voice** or **use female voice**.

Every Desktop model request has a separate Hermes session and permission scope. Follow-ups within three minutes can include up to five recent exchanges. A new task, stop or failed run clears the active task context. Use **new chat** to clear the visible conversation too. Additional desktop requests wait in the queue. Stop requests are forwarded to Hermes. Work already performed by a tool cannot be undone by stopping.

**Auto-approve Ultron commands** in the capsule menu is a local, opt-in setting. It answers supported Hermes command approval requests once for each matching run. It does not set a global allowlist, change Windows privileges, or skip account sign-ins. With it enabled, a misunderstood instruction or malicious content could lead to a destructive command without another prompt. Disable it for shared spaces or untrusted tasks.

## Try it

- `set a timer for five minutes`, `check timers`, `cancel all timers`. Up to eight local timers run while the app stays open. Paused and off modes suppress alerts.
- `17 times 23`, `12.5% of 240`, `what time is it?`
- `open insta`, `open Chrome and search Instagram`, `open WhatsApp`
- `open it in Edge instead`, `always open Instagram in Chrome`
- `open a new Brave tab and play piano on YouTube` opens the first matching video or a search page if no video can be verified. Autoplay depends on the browser.
- `open downloads`, `search my PC for invoice files`, `search YouTube for piano music`
- `teach work mode = open VS Code and Gmail`, then `work mode`
- `my shortcuts`, `forget shortcut work mode`, `stop learning shortcuts`, `clear launch history`
- `task history`, `vault activity`, `clear task history`, `new chat`

Ultron ranks launch suggestions by successful dispatch count. Dispatch means Windows accepted the launch request. The app may still be starting. Shortcuts support up to six known targets. Search terms are excluded from the on-disk launch counts.

You can save a job profile with phrases like `remember my target role is backend engineer`, `remember my job location is Dublin`, `remember my work style is hybrid` and `my CV path is C:\Documents\CV.docx`. Check it with `my job profile` or clear it with `forget my job profile`. These defaults are stored locally and added to career requests. The CV is read only when a tool opens it.

For more complex tasks, try asking Ultron to find a current role on an employer's site, tailor a copy of your CV from verified experience and draft a recruiter email. For direct contact requests, Ultron tries to fill a verified search box in WhatsApp Desktop. Hermes checks results and the chat header. Spoken requests ask for confirmation of the contact and message. The task guide also covers account forms and code improvement proposals. These are instructions for Hermes. Results depend on the enabled tools, model, account access and the target site's UI. Check generated documents and review irreversible actions. Model instructions alone cannot enforce a security boundary.

## Windows setup

Use Python 3.11, the WebView2 runtime and a working [Hermes Agent](https://github.com/NousResearch/hermes-agent) installation. This project is the desktop client. It expects Hermes in `%LOCALAPPDATA%\hermes\hermes-agent` with its own `venv`, a configured model, and the API server on `127.0.0.1:8642`. Set `API_SERVER_KEY` in the private `%LOCALAPPDATA%\hermes\.env` file. Keep the gateway bound to loopback.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe ultron_app.py
```

For a hidden launch run `Hermes_Control.vbs`. The tray starts and monitors Hermes. Exit shuts down the associated gateway. For desktop control expose `ultron_pc.py` through the Hermes pc tool and enable that toolset on the API server. The helper accepts JSON over standard input and returns JSON. The external Hermes configuration, plugin installation and personal profile are separate from this repo.

Cloud speech uses `VENICE_API_KEY` from the private Hermes environment for [Scribe v2 and Whisper Large v3](https://docs.venice.ai/pricing). A configured Groq key enables a final cloud fallback. Spoken replies use edge-tts from the client environment. Wake phrases require an installed English Windows speech recognizer. Ctrl+Alt+M works without one. Web search, email, browser control and messaging require the corresponding Hermes tools or existing signed-in apps.

## Privacy and sign-ins

- Local state lives in `%LOCALAPPDATA%\hermes-control`. Launch memory contains counts, shortcuts and explicit browser preferences. Activity stores up to 32 categories and run events. It does not record vault access itself.
- The taskbar sends complex requests and selected follow-up context to Hermes. The local voice.log records task identifiers, tools, timings and diagnostics. Cloud transcription sends recorded audio to a configured provider. Hermes and the providers have their own storage settings. Clearing task history only clears the local activity list.
- Never type credentials into chat. Ultron skips password-marked UI Automation fields and screens for common secret patterns. These checks cannot detect every sensitive item. Only allow trusted PC tools and review the gateway's actual permissions.
- For site logins, use a signed-in session or a separately provisioned origin-bound agent vault. `open agent vault` opens [AgentBrowser](https://www.getagentbrowser.com/) for evaluation. This third-party option records sessions. Review its privacy and approval controls before connecting it. No third-party vault is installed by this repository. Leave password creation, passkeys, codes and CAPTCHA to the vault or account holder.
- The optional legacy `Connect Gmail.cmd` helper is separate and uses the Windows keyring for Himalaya app passwords. Skip it if you prefer signed-in webmail. No keys, user sessions or vault records belong in Git.

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest -q -m "not online and not desktop"
.\.venv\Scripts\python.exe tests\smoke_view.py
```

The smoke test checks the actual hidden WebView without controlling the running assistant. Some legacy tests expect the installed Hermes web plugin. Tests marked online use paid APIs. Desktop tests interact with Calculator. The separate end-to-end harness changes power state and exercises exit. Run it only with the app closed and the desktop free.

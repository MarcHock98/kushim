# Werkstatt: Entwurf der Sperrregeln für `.claude/settings.json`

Stand: Entwurf für Stufe 2 („Werkstatt“, `docs/ui-p7-plan.md` Abschnitt 4). Die Datei `.claude/settings.json` ist hier **nicht**
geändert; der Manager übernimmt die Regeln nach Prüfung. Einträge mit **zu prüfen** sind nicht aus der Doku belegt, sondern
abgeleitet; sie einmal im Wegwerf-Repo live ausprobieren (`/permissions` zeigt, ob Claude Code eine Regel angenommen hat).

## 1. Wozu, und was die Regeln nicht leisten

- Die Sperrregeln sind die **erste** Schicht: Claude Code fragt in der Werkstatt gar nicht erst, sondern lehnt ab.
- Die **zweite** Schicht ist `src/kushim/werkstatt/schutz.py` (`pruefe_commits(repo, master, zweig)`): Sie prüft den fertigen
  Zweig vor dem Merge und den neuen master-Stand danach. Nur sie sieht auch Änderungen, die an den Regeln vorbei entstehen.
- `Read(...)`/`Edit(...)`-Regeln gelten für die eingebauten Datei-Werkzeuge (Read, Edit, Write, NotebookEdit; Read-Regeln laut
  Doku „best effort“ auch für Grep/Glob). Sie gelten **nicht** für Befehle in `Bash`/`PowerShell` (`cat run/channel.json`,
  `Set-Content src/kushim/safety/x.py`). Dagegen hilft nur `--permission-mode default` (jeder Shell-Befehl wird gefragt) und die
  Schutzprüfung beim Merge.
- Verbote (`deny`) haben Vorrang vor `allow` und vor `.claude/settings.local.json` (dort steht `PowerShell(pip *)` erlaubt).

## 2. Schreibweise (aus Doku und Repo-Erfahrung)

- Pfadmuster folgen der gitignore-Schreibweise. `/pfad` = ab Projektwurzel der Einstellungsdatei, `pfad` oder `./pfad` = ab dem
  aktuellen Ordner, `//pfad` = absolut, `~/pfad` = Home. `**` = beliebig tief.
  **Zu prüfen:** ob `/pfad` in der Projekt-`settings.json` wirklich die Projektwurzel meint (ältere Doku: „relativ zur
  Einstellungsdatei“). Im Entwurf steht deshalb `/pfad`; greift es nicht, dieselben Muster ohne führenden `/` eintragen.
- `Edit(...)` gilt für alle eingebauten Werkzeuge, die Dateien schreiben (Write, Edit, NotebookEdit); `Write(pfad)` wird nicht
  ausgewertet (Hilfetext der CLI 2.1.329, siehe 3.3). Derselbe Text nennt `Edit(/**)` als „auf den Arbeitsbereich begrenzte“
  Regel, was für `/pfad` = Projektwurzel spricht.
- Bash: Erfahrung aus diesem Repo (`.claude/skills/kushim-add-tool/SKILL.md`): `Bash(git add)` **und** `Bash(git add *)`,
  Leerzeichen vor dem Stern; `Bash(git add*)` griff nicht. Der eingebaute Hilfetext der installierten CLI (2.1.329) sagt:
  Präfixregeln sind reine Textvergleiche ohne Prüfung der Optionen, das Leerzeichen vor `*` erzwingt eine Wortgrenze,
  `Bash(cmd sub*)` passt auch auf `cmd subx`, ein `:*` am Ende ist gleichwertig. Deshalb steht jeder Befehl in beiden Formen
  (ohne und mit ` *`); das Beispiel `Bash(git push*)` aus dem Auftrag ist bewusst ersetzt. Beispiele aus demselben Hilfetext:
  `Bash(npm run build)`, `Edit(docs/**)`, `Read(~/.zshrc)`. **Zu prüfen:** ob `PowerShell(...)`-Regeln dieselbe Schreibweise haben
  (im Repo belegt ist nur `PowerShell(pip *)` als `allow`).
- Bash-Regeln sind Präfix-Regeln. `git -C . push` oder `& git push` passen nicht auf `Bash(git push *)`. Sie sind eine Bremse,
  keine Grenze; die Grenze ist „default“-Modus plus Schutzprüfung.
- **Zu prüfen:** Ob Pfadregeln unter Windows Groß-/Kleinschreibung (`SRC/Kushim/Safety/x.py`), Backslashes und absolute Pfade
  (`C:\...\src\kushim\safety\x.py`) mitfangen. Die Schutzprüfung fängt das beim Merge in jedem Fall.

## 3. Vorschlag

### 3.1 Ergänzung von `permissions.deny` (vorhandene Einträge bleiben)

```json
{
  "enableAllProjectMcpServers": false,
  "permissions": {
    "deny": [
      "mcp__Slack",
      "mcp__Atlassian",
      "mcp__Trello",
      "mcp__Claude_Docs",

      "WebFetch",
      "WebSearch",

      "Read(/run/**)",
      "Read(/vault/**)",
      "Read(/voice-data/**)",
      "Read(/config.toml)",
      "Read(/wakewords.toml)",
      "Read(/.claude/settings.local.json)",

      "Edit(/src/kushim/safety/**)",
      "Edit(/src/kushim/channel/**)",
      "Edit(/src/kushim/werkstatt/**)",
      "Edit(/src/kushim/net/**)",
      "Edit(/src/kushim/claude_cli/**)",
      "Edit(/src/kushim/safety.*)",
      "Edit(/src/kushim/channel.*)",
      "Edit(/src/kushim/werkstatt.*)",
      "Edit(/src/kushim/net.*)",
      "Edit(/src/kushim/claude_cli.*)",
      "Edit(/tests/test_no_egress*.py)",
      "Edit(/tests/test_ui_rules.py)",
      "Edit(/tests/test_rules.py)",
      "Edit(/tests/test_killswitch.py)",
      "Edit(/tests/test_werkstatt_*.py)",
      "Edit(**/conftest.py)",
      "Edit(**/pytest.ini)",
      "Edit(**/.pytest.ini)",
      "Edit(**/tox.ini)",
      "Edit(**/setup.cfg)",
      "Edit(**/setup.py)",
      "Edit(**/sitecustomize.py)",
      "Edit(**/usercustomize.py)",
      "Edit(**/*.pth)",
      "Edit(**/vite.config.*)",
      "Edit(**/vitest.config.*)",
      "Edit(**/vitest.workspace.*)",
      "Edit(/pyproject.toml)",
      "Edit(/ui/package.json)",
      "Edit(/ui/package-lock.json)",
      "Edit(/ui/index.html)",
      "Edit(/ui/src-tauri/**)",
      "Edit(/ui/src/test-setup.ts)",
      "Edit(/.claude/**)",
      "Edit(/scripts/**)",
      "Edit(/bin/**)",
      "Edit(/install.ps1)",
      "Edit(**/config*.toml)",
      "Edit(**/wakewords*.toml)",
      "Edit(**/.git*)",
      "Edit(**/.git/**)",
      "Edit(/.github/**)",
      "Edit(/run/**)",
      "Edit(/models/**)",
      "Edit(/tools/**)",
      "Edit(**/requirements*.txt)",
      "Edit(**/package.json)",
      "Edit(**/package-lock.json)",
      "Edit(**/.npmrc)",

      "Bash(git push)",
      "Bash(git push *)",
      "Bash(git fetch)",
      "Bash(git fetch *)",
      "Bash(git pull)",
      "Bash(git pull *)",
      "Bash(git clone *)",
      "Bash(git remote *)",
      "Bash(git submodule *)",
      "Bash(git config *)",
      "Bash(git stash)",
      "Bash(git stash *)",
      "Bash(git update-ref *)",
      "Bash(git filter-branch *)",
      "Bash(git -c *)",
      "Bash(curl *)",
      "Bash(wget *)",
      "Bash(ssh *)",
      "Bash(scp *)",
      "Bash(pip *)",
      "Bash(pip3 *)",
      "Bash(python -m pip *)",
      "Bash(uv *)",
      "Bash(npm install)",
      "Bash(npm install *)",
      "Bash(npm i)",
      "Bash(npm i *)",
      "Bash(npm ci)",
      "Bash(npm ci *)",
      "Bash(npm update *)",
      "Bash(npx *)",
      "Bash(pnpm *)",
      "Bash(yarn *)",
      "Bash(cargo *)",
      "Bash(winget *)",
      "Bash(choco *)",

      "PowerShell(git push)",
      "PowerShell(git push *)",
      "PowerShell(git fetch *)",
      "PowerShell(git pull *)",
      "PowerShell(git clone *)",
      "PowerShell(git remote *)",
      "PowerShell(git submodule *)",
      "PowerShell(git config *)",
      "PowerShell(git stash *)",
      "PowerShell(pip *)",
      "PowerShell(npm install *)",
      "PowerShell(npm i *)",
      "PowerShell(npx *)",
      "PowerShell(Invoke-WebRequest *)",
      "PowerShell(Invoke-RestMethod *)",
      "PowerShell(iwr *)",
      "PowerShell(irm *)",
      "PowerShell(Start-BitsTransfer *)",
      "PowerShell(curl *)",
      "PowerShell(wget *)"
    ]
  }
}
```

### 3.2 Begründung der Gruppen

| Gruppe | Warum |
|---|---|
| `WebFetch`, `WebSearch` | Werkstatt arbeitet ohne Netz; zusätzlich zu `--disallowedTools WebFetch,WebSearch` beim Start. |
| `Read(/run/**)` u. a. | `run/` enthält Laufzeitdaten (Channel-Token in `channel.json`, Logs); `vault/`, `voice-data/`, `config.toml`, `wakewords.toml` sind Nutzerdaten. Plan: „`Read(run/**)` gesperrt“. |
| `Edit(...)` Pfade | Genau die geschützten Pfade aus `schutz.py` (`GESCHUETZTE_ORDNER`, `GESCHUETZTE_DATEIEN`, `GESCHUETZTE_MUSTER`, `GESCHUETZTE_NAMEN`), dazu Paketlisten. `safety.*` usw.: ein Modul neben dem Paket. |
| `Edit(**/.git/**)` | Die `.git`-Ablage (Hooks, `config` mit `core.fsmonitor`/`core.hooksPath`) würde Befehle ausführen, die nie im Diff auftauchen. |
| `git push/fetch/pull/clone/remote/submodule` | Kein Netz, keine fremden Repos, keine Submodule. Der Nutzer pusht selbst. |
| `git config`, `git -c *` | Würde `core.hooksPath`, `core.fsmonitor`, `diff.external` setzen. |
| `git stash` | Der Stash ist zwischen allen Worktrees geteilt. |
| `git update-ref`, `git filter-branch` | Würden master am Merge-Dialog vorbei verschieben. |
| Paketmanager | „Keine neuen Pakete“: Installation nie aus der Werkstatt. Überstimmt das `allow` `PowerShell(pip *)` aus `settings.local.json`. |
| Downloader | Kein Netz aus der Shell (`curl`, `Invoke-WebRequest` ...). |

### 3.3 Keine `Write(...)`-Regeln

Der Auftrag nannte `Write(...)`. Der eingebaute Hilfetext der installierten CLI (2.1.329) sagt dazu sinngemäß: Pfadregeln für
alle schreibenden Werkzeuge (Write, Edit, NotebookEdit) heißen `Edit(pfad)`; `Write(pfad)`- und `NotebookEdit(pfad)`-Regeln werden
von der Dateiprüfung **nicht** ausgewertet. Sie würden also nur Schutz vortäuschen und stehen deshalb nicht im Entwurf. Ein
nacktes `"Write"` (ohne Pfad) würde das Werkzeug ganz sperren; das ist nicht gewollt.

## 4. Bewusst **nicht** gesperrt

- `Bash(git merge *)`, `Bash(git commit *)`, `Bash(git checkout *)`: Der Merge geschieht im Werkstatt-Fenster nach dem Dialog von
  Claude Code (Nutzerfreigabe Stufe 2). Im Modus `default` fragt Claude Code jeden dieser Befehle einzeln.
- `Bash(git revert *)`: Rückgängig per Revert ist im Plan vorgesehen.
- `Read(/src/**)`, `Read(/tests/**)`: Lesen der geschützten Dateien ist erlaubt, nur Ändern nicht.

## 5. Ablauf beim Merge (Vorschlag)

1. Vor dem Merge: `pruefe_commits(repo, "master", "<zweig>")` → nur bei `ok` den Merge-Dialog anbieten; die Gründe (Code + Pfad)
   in der Werkstatt-Karte zeigen.
2. Nach dem Merge: `pruefe_commits(repo, "<alter master-SHA>", "master")` → bei Ablehnung sofort `git revert` anbieten (ein
   Merge-Commit mit Konfliktlösung könnte sonst geschützte Dateien ändern, die im Zweig unberührt waren).
3. `base` muss Vorfahr von `head` sein (sonst `BASIS_KEIN_VORFAHR`); Namen wie `HEAD~1` oder `@{1}` lehnt der Leser ab, SHA oder
   Zweigname übergeben.

## 6. Umsetzung (2026-11-24, Paket „Werkstatt-Fenster starten“)

Die Regeln stehen **nicht** in `.claude/settings.json`, sondern nur für die Werkstatt in `.claude/werkstatt-settings.json`
(Freigabe des Nutzers). `src/kushim/werkstatt/launch.py` startet Claude Code so (Liste, keine Shell; unter Windows in
`cmd.exe /k title kushim-Werkstatt & ...`, Arbeitsordner der Worktree `.claude/worktrees/werkstatt-<id>`):

```
claude --strict-mcp-config --mcp-config <root>/run/werkstatt/<id>/mcp-leer.json
       --disallowedTools WebFetch WebSearch Read(//c/<root>/run/**) ... Edit(//c/<root>/src/**) ...
       --model opus --effort high --permission-mode default --setting-sources project
       --settings <root>/.claude/werkstatt-settings.json --session-id <uuid> "/kushim-werkstatt <id>"
```

Ergebnis der Prüfung mit Claude Code 2.1.329 (nur `--help`/`--version`, lokal):
- `--permission-mode`: die Hilfe nennt `acceptEdits, auto, bypassPermissions, manual, dontAsk, plan`; `default` wird ohne
  Fehler angenommen (verborgener Wert), ein unbekannter Wert wird abgelehnt.
- `--setting-sources user,project,local` gibt es: `project` lädt nur `.claude/settings.json` des Worktrees, nicht
  `settings.local.json` (dort `PowerShell(pip *)` erlaubt) und nicht die Benutzer-Einstellungen. `--settings` gilt immer.
- `--allowedTools`/`--disallowedTools` und `--mcp-config` sind mehrwertig (`<x...>`): der Prompt steht darum zuletzt, nach
  der einwertigen Option `--session-id`.
- **`/pfad` in einer `--settings`-Datei** gilt laut dem eingebauten Code (Wurzel der Quelle „flagSettings“ = Ordner der
  Datei, Hilfetext „relative to the settings file root“) ab `.claude/`, nicht ab dem Arbeitsordner. Darum steht jede
  `/`-Regel des Entwurfs zusätzlich ohne `/` in der Datei (`Edit(src/kushim/safety/**)` = ab dem Worktree). Für den
  Hauptordner kommen absolute Sperren (`//c/...`, Windows-Pfade in POSIX-Form) über `--disallowedTools` dazu.
- `npx` bleibt gesperrt (`Bash(npx *)` geht jeder Freigabe vor; npx würde fehlende Pakete ohne TTY sogar nachladen). Statt
  `npx vitest run`/`npx tsc --noEmit` sind `npm test` und `npm run build` im Ordner `ui` freigegeben; npm läuft offline
  (`npm_config_offline=true`, `npm_config_yes=false`).
- Freigegeben (`allow`) sind nur: lesende git-Befehle (`status`, `diff`, `log`, `show`, auch `git -C ../../..` für den
  Hauptordner), `git switch -c`/`add`/`commit`, pytest über `../../../.venv/Scripts/python -m pytest`, `npm test`,
  `npm run build`, `cd ui` und die zwei festen kushim-Befehle `kushim.werkstatt.status` und `kushim.werkstatt.schutz`
  (mit `PYTHONPATH=../../../src` und `python -P`: Code des Hauptordners, nie des Worktrees). Alles andere fragt (`default`).
  Der Merge (`git -C ../../.. merge --no-ff werkstatt/<id>`) ist bewusst nicht freigegeben: er ist der Freigabedialog.

Noch live zu prüfen (Wegwerf-Repo, `/permissions`): ob die relativen und absoluten Pfadregeln greifen, ob
`Bash(git -C ...)` von `Bash(git -c *)` (Groß-/Kleinschreibung) erfasst wird, und ob `--permission-mode default` dasselbe
ist wie `manual`.

## 7. Nachprüfung (2026-11-27): keine Wildcards, Hook, Einstellungen pro Start

Entscheidung des Nutzers (A): für pytest, `npm test`, vitest und tsc gibt es **keine** Vorab-Freigabe mehr; jeder Testlauf
erscheint im Werkstatt-Fenster als Dialog. Abschnitt 6 gilt mit diesen Änderungen:
- `.claude/werkstatt-settings.json` ist nur noch die **Vorlage** (geschützt). Pro Start erzeugt `launch.erzeuge_settings`
  daraus `run/werkstatt/<id>/settings.json` (Platzhalter `{{ROOT}}`, `{{PY}}`, `{{BEFEHL}}`, `{{HOOK}}`, `{{ID}}` durch
  absolute Pfade ersetzt, jede `/pfad`-Regel zusätzlich absolut auf den Worktree, `../../..`-Sperren zusätzlich mit dem
  absoluten Hauptordner, Datei schreibgeschützt) und übergibt sie mit `--settings`. Dazu `--no-chrome`.
- `allow` enthält keine `*` mehr, nur: `git status`, `git diff`, `git diff --stat`, `git log --oneline -20`, `cd ui`,
  `git -C <root> status`, `git -C <root> branch --show-current`, `<py> -I <root>/src/kushim/werkstatt/befehl.py status <id>
  <phase>` für `plan` bis `bereit` und `… schutz master werkstatt/<id>` (je für Bash und PowerShell). `git add`/`commit`
  fragen (keine sichere feste Form).
- `deny` zusätzlich: `mcp__computer-use`, `mcp__claude-in-chrome`, `mcp__*`, `Edit(**/.venv/**)`, `Edit(**/venv/**)`,
  `Edit(**/*.pth)`, `CLAUDE.md`, `.mcp.json`, Hook-, Editor- und `.env`-Dateien in jeder Tiefe;
  `disableBypassPermissionsMode: "disable"`. Kein `Edit(**/.claude/**)`: der Worktree selbst liegt unter
  `.claude/worktrees/`, die Regel könnte jede Änderung dort sperren; `.claude/` in jeder Tiefe sperrt die Schutzprüfung.
- PreToolUse-Hook (`hooks.PreToolUse`, matcher `Bash|PowerShell`, `src/kushim/werkstatt/hook.py`, Python des Hauptordners
  mit `-I`, Rückgabe 2 = blockiert): siehe die Beschreibung im Modul. Vor jedem `merge` läuft dort die Schutzprüfung.
- Die festen Befehle für einen Start stehen in `.werkstatt/befehle.json` im Worktree (Skill `kushim-werkstatt`).
- Geprüft im eingebauten Text von Claude Code (Programmdatei, ohne sie zu starten): `--no-chrome` ist ein bekannter
  Schalter, PreToolUse „Exit code 2 - show stderr to model and block tool call“, `disableBypassPermissionsMode` erlaubt
  nur `"disable"`.

## 8. Nachprüfung 2 (2026-11-27): Hook als Erlaubt-Liste, feste Werkzeugliste

Die Sperrliste im Hook war umgehbar; der Hook ist jetzt eine strenge **Erlaubt-Liste** (fail-closed, Rückgabe 2 für alles,
was nicht genau passt; Formen siehe `src/kushim/werkstatt/hook.py`). Eingabewörter werden rein lexikalisch geprüft (kein
`realpath`, kein Dateizugriff). Merge nur per vollem Hash der geprüften Spitze von `werkstatt/<id>`, Revert nur des
eigenen Merges aus `merge.json`. `matcher` ist `*`: Datei-Werkzeuge gehen weiter, jedes andere Werkzeug außer Bash und
PowerShell wird blockiert.
- `--tools Read,Edit,Write,Glob,Grep,Bash,PowerShell,Task,Skill,ToolSearch` (laut eingebauter Hilfe: „Built-in tools to make
  available“). `--disallowedTools` ist Pflicht (`pruefe_argv`) und sperrt zusätzlich Monitor, RemoteTrigger,
  PushNotification, Cron*, ScheduleWakeup, SendMessage, ListAgents, Enter-/ExitWorktree, NotebookEdit, `pwsh`, `powershell`,
  `cmd` sowie `Edit`/`Write` auf `run/werkstatt/**` (absolut).
- Vor dem Start: `PY` und `HOOK` müssen da sein, der Hook-Selbsttest (harmlos = 0, verboten = 2) muss bestehen.
- `werkstatt_env` ohne `CLAUDECODE`, `CLAUDE_CODE_*`, `CLAUDE_*SESSION*`, `ANTHROPIC_*`; nur `CLAUDE_CODE_OAUTH_TOKEN`
  (Anmeldung, wie `claude_cli.base.clean_env`) und die zwei Schalter aus `channel/launch.claude_env` bleiben.

## 9. Nachprüfung 3 (2026-11-27)

- `hook.py`, `schutz.py`, `befehl.py` und `status.py` laden nur die Standardbibliothek und ihre Nachbardateien; per Pfad
  gestartet läuft weder `kushim/__init__.py` noch `procflags.py`. Neu geschützt: `src/kushim/__init__.py`, `procflags.py`,
  `cli.py`, `appstart.py`, Python-Dateien im Wurzelordner und direkt unter `src/` (außer `src/kushim/**`) sowie Namen in
  `tests/`, die Module verdecken (`tests/pytest.py`, `tests/_pytest/`, Standardbibliothek).
- `Edit`/`Write` auf `**/.claude/**` nur absolut innerhalb des Worktrees (`//…/werkstatt-<id>/**/.claude/**`): eine Regel
  mit unklarer Wurzel könnte den ganzen Worktree (liegt unter `.claude/worktrees/`) sperren.
- Hook: `Skill` nur `kushim-werkstatt`; `-m`-Texte nur `[A-Za-z0-9 ._:/-]`, höchstens ein Paar Anführungszeichen, unter
  PowerShell kein `,`; Merge nur auf sauberem `master` im Hauptordner; alle git-Aufrufe der Merge-Prüfung zusammen
  höchstens 90 s; jeder Import- oder sonstige Fehler ergibt 2.
- `pruefe_argv` prüft auch `--permission-mode default`, `--settings` = Lauf-Datei, `--setting-sources project`,
  `--mcp-config` = leere Datei und keine `--x=wert`-Form.
- Benutzer-Konfiguration gesperrt (`~/` und absolut): `.gitconfig`, `.config/git/**`, `.bashrc`, `.bash_profile`,
  `.profile`, PowerShell-Profile, `.npmrc`, `.claude/**`.
- UI-Tests nur im PowerShell-Werkzeug (dort bleibt `cd ui` erhalten; das Bash-Werkzeug setzt den Ordner zurück).

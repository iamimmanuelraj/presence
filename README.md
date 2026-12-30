<div align="center">
	<img src="presence/public/images/presence-logo.svg" height="80" alt="Presence logo">
	<h1>Presence</h1>
	<p>Control who shows up as viewing a document in Frappe.</p>
	<p>
		<a href="https://github.com/iamimmanuelraj/presence/actions/workflows/ci.yml"><img src="https://github.com/iamimmanuelraj/presence/actions/workflows/ci.yml/badge.svg?branch=version-16" alt="CI"></a>
		<img src="https://img.shields.io/badge/Frappe-v16-0089FF" alt="Frappe v16">
		<img src="https://img.shields.io/badge/license-AGPL--3.0-blue" alt="License: AGPL-3.0">
	</p>
</div>

Frappe shows who is viewing a form as avatars at the top of it: the live viewer list. It also keeps a View Log of who opened which document. With Presence, a System Manager hides chosen users from both, on chosen DocTypes, at chosen times.

The hiding happens on the server, so it holds however a document is reached: Desk, the [Frappe JS SDK](https://github.com/frappe/frappe-js-sdk), the [Frappe React SDK](https://github.com/The-Commit-Company/frappe-react-sdk), the REST and RPC API, or a raw Socket.IO connection.

<p align="center">
	<a href="https://www.youtube.com/watch?v=rzdPWiK3wkg"><img src="https://github.com/iamimmanuelraj/presence/raw/develop/docs/videos/presence-launch-readme.jpg" width="720" alt="Watch the Presence launch video (23 seconds)"></a>
	<br>
	<a href="https://github.com/iamimmanuelraj/presence/tree/develop/docs/videos">More videos: a demo, an intro, a feature showcase and a vertical teaser</a>
</p>

## Features

Every feature has its own switch. Who, where and when to hide can be combined in every way, with one exception: Own Time Window needs Selected Users, and takes the place of When to Hide for that user. Only the ticked days still count.

| Feature | What it hides |
|---|---|
| **Live Viewers** | Hidden users are left out of the live viewer list on every other viewer's screen. The name never reaches their browser. |
| **View History** | View Log keeps no new views by hidden users. They do not appear in a form's view history, the View Log list, reports or the API. Views that were logged earlier, or outside the schedule, stay. |

Each feature applies to the users, DocTypes and times you choose:

| Setting | Options |
|---|---|
| **Who to Hide** | Everyone, Selected Users, or Everyone Except Selected Users |
| **Where to Hide** | All DocTypes, Selected DocTypes, or All DocTypes Except Selected |
| **When to Hide** | Always, a Daily Time Window on chosen weekdays, or a Date and Time Range |
| **Own Time Window** | With Selected Users, a row can have its own From and To time. For example: "hide Bob from 13:00 to 14:00 on weekdays". Add the user again for a second window |
| **Exceptions** | Roles That Can See Hidden Users still see everyone in the live viewer list |

A user is hidden when Presence is enabled, the feature is on, and the user, the DocType and the moment are all in scope. Everyone always sees themselves.

Daily windows use the system time zone from System Settings. The form shows the From and To of a date range in the time zone of whoever opens it, like every date and time in Desk. A window whose end is before its start runs past midnight and belongs to the day it starts on: 22:00 to 06:00 on Monday covers Monday night and Tuesday morning.

## Installation

Presence needs Frappe v16. It works with both of Frappe's realtime servers (Node, the default, and Python), and is tested on MariaDB, which CI uses, and on SQLite.

### On your own bench

```bash
cd ~/frappe-bench
bench get-app https://github.com/iamimmanuelraj/presence --branch version-16
bench --site your-site install-app presence
bench restart
```

`bench restart` is for production. In development it restarts nothing: stop `bench start` with Ctrl+C and start it again. Restarting only `bench socketio` is not enough after installing, because the web server that is still running does not know the new app and answers the site with errors.

Always restart, even when another site on the bench already has Presence. Pages that were open before the install keep showing everyone until the realtime server restarts or the page is reloaded. Desk asks people to refresh them. Restart after every update of Presence too.

Then open **Presence Settings** from the apps screen or the awesomebar. Nothing is hidden until you [set it up](#setting-it-up).

### With Frappe Manager

Frappe Manager runs the web server and the realtime server in separate containers, so tell Presence once where the web server is. Open a shell in the bench:

```bash
fm shell your-bench
```

Run these in it, then leave it with `exit`:

```bash
bench get-app https://github.com/iamimmanuelraj/presence --branch version-16
bench --site your-site install-app presence
bench set-config -g webserver_host frappe
```

Then restart the bench:

```bash
fm restart your-bench
```

From Frappe Manager 1.0 on, the command is `fmx` instead of `fm`.

### With Pilot

```bash
pilot -b your-bench get-app https://github.com/iamimmanuelraj/presence --branch version-16
pilot -b your-bench install-app your-site presence
pilot -b your-bench restart
```

In development, stop `pilot start` with Ctrl+C and start it again instead of the last command.

### On Frappe Cloud

This needs a private bench group, on Frappe v16.

1. In the bench group, open **Apps** and press **Add App**. Pick Presence, or **Add from GitHub** with this repository and the branch `version-16`.
2. Deploy the update of the bench group, with your site selected.
3. On the site, open **Apps**, press **Install App** and pick Presence.
4. Reload the pages of the site that are open.

### When the web server runs somewhere else

Presence's realtime handlers ask your site's web server who may see whom. They call `webserver_host` and `webserver_port` from `common_site_config.json`, or the same machine when `webserver_host` is not set. If the web server runs on another machine or in another container than the realtime server, set `webserver_host` once with `bench set-config -g webserver_host <host>`, and restart the realtime server. Until the web server can be reached, nobody is shown as a viewer, and the Node realtime server's log says why.

## Uninstalling

Uninstalling deletes your rules, and everyone shows up as a viewer again. To only stop hiding, untick **Enable Presence** instead: that keeps the rules. If you may want them back later, note them down first, because a new install starts with empty settings.

### From your own bench

1. In the bench's folder, uninstall Presence from the site while the bench is running. Frappe asks you to confirm, and backs up the database first. Presence then cleans up after itself, as [described below](#what-an-uninstall-removes).

	```bash
	bench --site your-site uninstall-app presence
	```

2. Repeat that for every other site that should lose Presence. `bench --site your-site list-apps` shows whether a site has it.
3. When no site uses Presence any more, remove it from the bench. The command stops with an error if a site still has it.

	```bash
	bench remove-app presence
	```

4. Restart, with `bench restart` in production, or by stopping and starting `bench start` in development. Do this even if you skip step 3. Until then, people on pages that were already open see only themselves as viewers. Desk asks them to refresh the page, which helps too.

If you set `webserver_host` only for Presence, take it out before the restart: `bench config remove-common-config webserver_host`. Frappe's own realtime server uses it as well, so leave it if the bench needed it before.

### With Frappe Manager

Run steps 1 to 3 in `fm shell your-bench`, then `fm restart your-bench`.

### With Pilot

Pilot makes no backup when it uninstalls an app, so take one first if you want one.

```bash
pilot -b your-bench uninstall-app your-site presence
pilot -b your-bench restart
```

This also removes Presence from the bench when no other site uses it. In development, stop and start `pilot start` instead of the last command.

### On Frappe Cloud

1. On the site, open **Apps**, and choose **Uninstall** in the menu next to Presence. You can tick an offsite backup there.
2. When no site of the bench group uses it any more, open **Apps** in the bench group, choose **Remove App** in the menu next to Presence, and deploy.
3. Reload the pages of the site that are open.

### What an uninstall removes

Frappe deletes Presence Settings with its change history, and Presence's DocTypes, tables and module. Presence's own uninstall hook then removes the rest from the site:

- The copies of the settings, DocTypes and module that Frappe puts in **Deleted Document**. They name the users that were hidden.
- Custom fields, changed properties and changed permissions of Presence's own DocTypes. They would come back with a new install.
- The secret that the two servers share in Redis. If another site of the bench still uses Presence, a new one is made by itself.

Up to version 16.1.0, these three stay behind. With `--dry-run` nothing is removed. Frappe's own viewer list and View Log work as before. Views that were hidden while Presence was on were never kept, so they don't come back.

This stays, and none of it changes how the site works:

| What | Where | How to remove it |
|---|---|---|
| The database backup, which holds the rules | `sites/your-site/private/backups` | Delete the files, or uninstall with `--no-backup` |
| The app's code | `archived/apps` in the bench | Delete the folder, or run `bench remove-app` with `--no-backup` |
| A link to the app's logo, which leads nowhere | `sites/assets/presence` in the bench | Goes with the next `bench build` |
| What you made yourself, such as a Client Script for Presence Settings, and Frappe's Permission Log | The site | Delete it in Desk if you don't need it |

## Setting it up

1. Tick **Enable Presence**.
2. Under **What to Hide**, switch on **Live Viewers**, **View History** or both.
3. Under **Who to Hide**, pick Everyone, Selected Users or Everyone Except Selected Users, and add users if needed.
4. Under **Where to Hide**, keep All DocTypes or narrow it to some.
5. Under **When to Hide**, keep Always or set a daily window or a date range.
6. Under **Exceptions**, add any roles that should still see everyone, such as an auditor role.

A live viewer list on screen follows the schedule: it updates when a time window starts or ends. After you save changes to the settings, the schedule included, it updates the next time someone opens or closes that document.

### Examples

| Goal | Settings |
|---|---|
| Managers can review salary slips without anyone seeing them | Live Viewers and View History on, Selected Users: the managers, Selected DocTypes: Salary Slip |
| Nobody sees anyone else on any form | Live Viewers on, Everyone, All DocTypes |
| Support staff are the only ones ever shown | Live Viewers on, Everyone Except Selected Users: the support staff |
| Hide everyone in the evening and at night | Live Viewers on, Everyone, Daily Time Window 18:00 to 09:00, all seven days |
| Hide an auditor during the audit week only | Live Viewers and View History on, Selected Users: the auditor, Date and Time Range for that week |

## How it works

All rules live in one place, `presence/visibility.py`, and every route asks it.

- **Live Viewers.** Frappe sends the live viewer list from its realtime server when someone opens or closes a form. Presence takes over Frappe's `doc_open` and `doc_close` realtime events through Frappe's own per-app realtime extension point: `realtime/handlers.js` for the Node server and `presence/realtime/handlers.py` for the Python server. Each viewer is sent their own list when they open a document, and again only when that list changes. On a bench that serves several sites, sites without Presence keep Frappe's exact behavior. If Presence cannot read its rules, for example while the web server restarts, each viewer is sent only themselves, and the right list follows once it can.
- **View History.** A `View Log` `after_insert` hook removes the entry when its viewer is hidden, judged at the moment of the view. This covers Frappe's deferred inserts too. No Deleted Document copy is kept, and the realtime list update that would name the viewer is not sent.
- **For your own apps.** `presence.api.get_my_status` tells a signed-in user, for each feature, whether they are hidden right now. An SDK app can use it for a "you are hidden" badge. Pass a `doctype` to ask about that DocType. Without one, the answer is `true` when there is any DocType where the user is hidden.

Apart from that realtime takeover, Presence uses only Frappe's own extension points: DocTypes, whitelisted API methods, and the hooks `doc_events`, `add_to_apps_screen`, `app_home`, `after_install` and `after_uninstall`. It overrides none of Desk's JavaScript and patches nothing in Frappe's code.

## What Presence does not hide

- Edits. Who changed a document stays in its version history and timeline, as an audit trail should.
- The `_seen` marker on DocTypes with **Track Seen** turned on. Frappe has no hook for it. If that matters, turn Track Seen off. For a DocType of your own, untick it in the DocType. Customize Form does not have it, so for a DocType of Frappe or another app, add a Property Setter: applied on `DocType`, property `track_seen`, property type `Check`, value `0`. Names that are already in `_seen` stay.
- What a System Manager can read in the database, logs or backups.

## Moving from Ghost

Presence was called Ghost until it was renamed. Frappe cannot rename an installed app, so a site moves over in three steps.

1. Install Presence next to Ghost. It copies Ghost's settings.

	```bash
	bench get-app https://github.com/iamimmanuelraj/presence --branch version-16
	bench --site your-site install-app presence
	```

2. Open Presence Settings and check that every rule is there.
3. Uninstall Ghost, remove it from the bench, and only then restart, because both apps take over the same realtime events. If several sites of the bench use Ghost, move all of them before the restart.

	```bash
	bench --site your-site uninstall-app ghost
	bench remove-app ghost
	bench restart
	```

Presence reads both Ghost 16.x and Ghost 0.x settings and never changes Ghost's own data. Ghost 0.x could hide "everyone on these DocTypes plus these users everywhere" at once. Presence rules intersect, so in that case only the DocType rule is carried over and the install prints a note.

To copy Ghost's settings again later, while Ghost is still installed, run `bench --site your-site execute presence.install.import_from_ghost --kwargs "{'force': True}"`. That replaces every rule in Presence Settings.

## Tests

These tests run for every change:

- **Every combination of settings**: 288 of them, each for 2 features, 2 users, 2 DocTypes and 5 moments. That makes 11,520 checks against a hand-written truth table. The 288 are 3 switches (2 × 2 × 2), 4 choices of users (3, plus Selected Users with Own Time Window), 3 choices of DocTypes and 3 schedules.
- **Time windows**: boundaries, overnight windows, weekdays, whole-day windows, open-ended ranges, and Own Time Window.
- **Every route for View History**: Desk's form load, the deferred insert, `/api/resource`, `frappe.client.get_list`, `frappe.client.get_count` and the realtime list update.
- **Live viewers end to end**: `presence/tests/realtime_e2e.js` opens one document with three real Socket.IO clients and goes through 20 cases, on the Node and on the Python realtime server. One of them checks that Frappe's other realtime events still arrive. It fails if any client is ever sent a hidden user's name, or an update that only a hidden user can explain.
- **Realtime handlers on their own**: `presence/tests/*.test.js` and `presence/tests/test_realtime_handlers.py` check the Node and the Python handlers case by case, without a running server.
- **Frappe's own handlers**: `presence/tests/test_frappe_handlers.py` fails when Frappe changes the realtime handlers that Presence stands in for, so that the change can be carried over.
- **Settings validation and permissions**, and the realtime endpoint's guards.
- **Uninstalling end to end**: `presence/tests/uninstall_e2e.py` runs a dry run, an uninstall and a new install on one of two sites, and searches every table of that site for what is left.

Run the tests on a test site, not on one that people use: they make users, roles, DocTypes and documents. The Python tests put the site's Presence Settings back when they are done, and leave a site with data of the Ghost app alone. The end-to-end run leaves Presence switched off.

```bash
bench --site test_site set-config allow_tests true
bench --site test_site run-tests --app presence
node --test apps/presence/presence/tests/*.test.js

# with the bench running (bench start), on a test site:
node apps/presence/presence/tests/realtime_e2e.js --site test_site \
	--client apps/frappe/node_modules/socket.io-client
```

CI runs all of this on every pull request, plus the Frappe Marketplace's own Semgrep rules.

## Releasing

Presence supports Frappe v16. Releases are made from the `version-16` branch and numbered 16.x. The version lives in `presence/__init__.py`, and it is what `bench version` and the installed apps list show.

1. Optionally add notes in `.github/release-notes/v<version>.md` on `develop`. Without them, the notes are generated from the commits.
2. Bring the new code to `version-16`. The workflow does not do this, and a fix that is only on `develop` is not in the release. Merge `develop` in a branch, without the parts that only `develop` has:

	```bash
	git fetch origin
	git switch -c release/<version> origin/version-16
	git merge --no-ff --no-commit origin/develop
	git rm -rf --ignore-unmatch docs/videos .github/release-notes .github/scripts .github/workflows/release.yml
	```

	The merge can stop with conflicts in `README.md` and in the removed files. That is expected. In `README.md`, take the version from `develop` without this section. Commit, open a pull request into `version-16` and merge it with a merge commit.
3. In the Actions tab, open **Release** and press **Run workflow**.
4. Pick the branch and the version: **patch** (16.0.0 to 16.0.1), **minor** (16.0.0 to 16.1.0), **keep** for the version that is already set, or an exact version.
5. Keep **latest** ticked, and start the workflow. With **dry run** ticked, it only shows what it would do.
6. Tell the marketplaces about the new version, as [marketplace/README.md](marketplace/README.md) describes.

The workflow commits the new version to the release branch, tags that commit and publishes the GitHub release. It also sets the version on `develop`, which carries the same code. So the app, the tag and the release always show the same version. It stops if that version was already released.

## Contributing

This app uses `pre-commit` for formatting and linting:

```bash
cd apps/presence
pre-commit install
```

It runs ruff, eslint and prettier.

## License

AGPL-3.0. See [license.txt](license.txt).

## Privacy and terms

Presence keeps its data in your own site and sends nothing out. See the [privacy policy](PRIVACY.md) and the [terms of service](TERMS.md).

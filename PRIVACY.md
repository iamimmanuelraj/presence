# Privacy policy for Presence

This policy covers Presence, an app for Frappe published by Immanuel Raj.

## What Presence stores

Presence runs inside your own Frappe site. It stores its rules in that site's database, in Presence Settings: the users, DocTypes, roles and times you choose. It keeps nothing outside your own site and the servers that run it.

Presence's realtime handlers also keep, in the realtime server's memory, which documents each open connection is viewing, so they can send each viewer the right list. That goes when the connection closes. The two servers also share a random secret in the bench's Redis, which holds nothing about your users.

## What Presence uses

To apply those rules, Presence reads who has a document open, the roles of the people viewing it, and the View Log entries that Frappe creates. When View History is on, it deletes the entries of hidden users from your site as they are created. They are not kept anywhere else and can't be brought back.

When you install Presence on a site that still has the Ghost app (16.x or 0.x), Presence reads Ghost's settings once to copy them into Presence Settings. It doesn't change Ghost's data.

## What Presence sends out

Nothing leaves your site. The app has no analytics or tracking, and it doesn't send your data to the publisher or to anyone else. Its realtime handlers talk only to your own site's web server and database, and to your bench's Redis.

## Your host

Whoever hosts your site, such as Frappe Cloud, handles its data under their own privacy policy.

## Deleting the data

Clear the rules in Presence Settings, or [uninstall Presence](README.md#uninstalling) from the site to remove its settings.

Frappe keeps copies that can still name the users, DocTypes and roles you had chosen:

- Presence Settings keeps a history of its changes, as Version records. They stay when you clear the rules, and go when you uninstall Presence.
- Uninstalling Presence also removes the copy of its settings that Frappe puts in Deleted Document. Up to version 16.1.0 that copy stays.
- Uninstalling an app with `bench` also makes a database backup in the site's `private/backups` folder, unless you run it with `--no-backup`. Backups you made earlier hold the settings too.

In Desk, a System Manager can delete a Deleted Document record, and Administrator the Version records.

Uninstalling Presence removes the random secret from the bench's Redis too.

## Questions

Open an issue at https://github.com/iamimmanuelraj/presence/issues. Issues are public, so leave personal data out of them.

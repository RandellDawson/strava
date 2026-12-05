# My Strava Tools

This repo has two main components.
1. A set of one-off scripts to perform various tasks like updating a batch of activities' visibility statuses.
2. A webook to receive strava events such as new activities so as to automatically rename the activity based on factors such factors as distance and/or heart rate information.  Other functionality could include adding the temperature and humidity ranges during the activity to the description field. 

## One-Off Scripts


## Webhook Functionality

## Shared OAuth token storage

On Linux, authorization requires `flock` (util-linux). The webhook and CLI
must run under the same OS account. Tokens are stored in
`~/.config/strava/tokens.json` (0600), in a private directory (0700).
The existing REFRESH_TOKEN environment variable is used only to initialize
the store. Subsequent refreshes use the persisted token. Never commit or
print this file. Do not delete the lock file while any caller is running.

Stop old application processes before initializing the shared store.
Do not run older CLI versions concurrently. If rolling back, stop all
callers and securely update the old application's refresh token from the
latest stored token before restarting. If a refresh token is revoked or
lost, reauthorize with Strava and replace the stored state while all
callers are stopped. Protect any backups containing credentials.
Tests use simulated OAuth responses and temporary directories.

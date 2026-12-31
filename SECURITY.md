# Security

## Report a problem

Please report security problems privately: open the
[Security tab](https://github.com/KlawsFX/houdini-copilot/security) and press
**Report a vulnerability**. Only the maintainer sees the report. Please do not
open a public issue for it.

Say which version you use, what you did, and what happened. A short script or
a few steps to repeat it help most.

## Which versions get fixes

Only the latest release. Versions before 0.4.0 let other programs and web
pages send commands to an open Houdini: please update.

## What counts

- Anything that lets another person, another program or a web page run
  commands in Houdini through Copilot.
- Anything that reads or changes other people's data on the hub
  (`hub.klawsfx.com`).
- Anything that makes an update install something other than the published
  Setup.

Please do not run load tests against the hub: it is a small server. The hub's
code is in `server/`, so you can run a copy of your own.

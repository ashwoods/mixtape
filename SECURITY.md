# Security

## Reporting a vulnerability

Report it privately with GitHub's
[Report a vulnerability](https://github.com/ashwoods/mixtape/security/advisories/new) form, not in a
public issue. Say which version you ran (`mixtape --version`), what an attacker can do, and how
to reproduce it. Fixes go into the next release; older releases get none.

## What mixtape protects, and what it does not

`mixtape run --http` and `mixtape.interfaces.http.serve` have no authentication. They bind to
`127.0.0.1` by default; anyone who can reach a server on another address can control its player,
and a player that can write a `location` property and play can read and write files. That is the
design, not a vulnerability.

The server refuses a request whose `Origin` is not its `Host`, or whose `Host` is a DNS name
other than this machine's, so a web page you visit cannot control a player on your machine by a
cross-origin request or by DNS rebinding. A way around those checks is a vulnerability: please report it.
[Security](https://shashi.to/mixtape/http/#security) in the HTTP page has the details.

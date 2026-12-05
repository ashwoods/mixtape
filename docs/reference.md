# API reference

The public API, generated from its docstrings. For how to use it, see [Writing an application](library.md).

::: mixtape.Player

::: mixtape.Feature

## prop and command

::: mixtape.prop
    options:
      heading_level: 3

::: mixtape.command
    options:
      heading_level: 3

## History

::: mixtape.player.history.origin
    options:
      heading_level: 3

::: mixtape.spec.HistorySpec
    options:
      heading_level: 3

::: mixtape.spec.EditsSpec
    options:
      heading_level: 3

::: mixtape.events

::: mixtape.exceptions

## HTTP interface

::: mixtape.interfaces.http.serve
    options:
      heading_level: 3

::: mixtape.interfaces.http.create_app
    options:
      heading_level: 3

### The WebSocket's messages

The messages of `WS /api/events` and their JSON Schema, as [the HTTP API](http.md#events-the-websocket)
describes them. A `ServerMessage` is one of the models with a `type`; a `ClientMessage` is a
`CommandRequest` or a `SetRequest`.

::: mixtape.interfaces.protocol
    options:
      heading_level: 4

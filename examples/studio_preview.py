"""The Studio of examples/studio.py, watched in the browser: its screen and its thumbnail are
mixtapesinks, and the tone plays on the screen's sound. Needs mixtapesink (`mixtape[sink]`).

mixtape run --http 8047 examples/studio_preview.py:StudioPreview
"""

# --8<-- [start:player]
from studio import Studio


class StudioPreview(Studio):
    description = (
        "videotestsrc name=cam is-live=true pattern=smpte ! video/x-raw,width=640,height=360"
        " ! tee name=t"
        "  t. ! queue ! mixtapesink name=screen"
        "  t. ! queue ! videoscale ! video/x-raw,width=160,height=120 ! mixtapesink name=thumb"
        "  audiotestsrc name=tone is-live=true wave=ticks ! volume name=vol ! screen.audio"
    )


# --8<-- [end:player]

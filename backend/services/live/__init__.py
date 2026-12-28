"""The live channel (S123 - LIVE-L1 to L4, S18 - LIVE-CHANNEL-DESIGN): one line per tab, per person and business, that
says only "this changed" (a kind and an id); each screen then reads its own figures again with the person's rights.

    watch.py     the watcher: one task per backend process, one read of the marks a second, the wake of local lines
    channel.py   one line: ready, replay, fold, note, reset, again, keepalive, closed (GET /brain/v2/live)
"""

"""Facts, corrections and forgetting.

Kalmex keeps the facts people state in chat in one store, and every answer and every job reads it (services/mind/facts.py).
The AI picks the facts up in its own turn (its remember tool, no second model) and forgets them only from an approved card.
The rules:

  - what the owner says directly wins: authority owner 4, admin 3, member 2, pasted or forwarded text 1; a lower
    statement never replaces a higher one (it is kept as unconfirmed, for the owner to confirm or drop);
  - pasted or forwarded text, a member's price or policy, and another person's personal detail told second-hand
    wait for the owner or an admin (unconfirmed, never a value);
  - every fact keeps where and when it came from: the exact words, the message, the date and the author; the words
    must stand in the person's own message of that turn (the database checks it);
  - a correction replaces the old value: the AI is given only the value in force. The messages of the chat stay as they
    were written, the old value too;
  - a forget removes the fact and linked values, records model hide provenance, and removes the source message
    when its own author forgets; a chat card runs only with the person who approved it;
  - personal facts belong to their person (private like their chats); business facts to the business.

    services/stated_facts/terms.py     the name a fact is kept under, and what of a message was pasted
    services/stated_facts/store.py     who may see what
    routers/facts.py                   the Facts window's API: list with origin, correct, forget, confirm

(The computed business numbers, such as revenue, are no stated facts.)
"""

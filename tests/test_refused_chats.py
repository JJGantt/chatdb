"""send_message refuses every conversation in REFUSED_CHATS, however it is addressed.

Runs against a fake chat.db and a stubbed AppleScript call, so nothing is ever sent:
    ~/repos/messages-mcp/.venv/bin/python -m unittest discover -s tests
"""

import pathlib
import sqlite3
import tempfile
import unittest
from unittest import mock

import chatdb

REFUSED = next(iter(chatdb.REFUSED_CHATS))
NAME = chatdb.REFUSED_CHATS[REFUSED]
MEMBERS = ["+15550000001", "+15550000002", "member@example.com"]


def fake_db(path):
    db = sqlite3.connect(path)
    db.executescript("""
        create table chat (ROWID integer primary key, guid text, style integer,
                           display_name text, chat_identifier text);
        create table handle (ROWID integer primary key, id text);
        create table chat_handle_join (chat_id integer, handle_id integer);
        create table chat_message_join (chat_id integer, message_id integer, message_date integer);
    """)
    chats = [
        # rowid, guid, style, name, identifier, members
        (1, f"iMessage;+;{REFUSED}", 43, NAME, REFUSED, MEMBERS),
        (2, f"SMS;+;{REFUSED}", 43, None, REFUSED, MEMBERS),           # the same thread, split
        (3, "iMessage;+;chat111", 43, NAME.upper(), "chat111", ["+15559999999"]),  # same name
        (4, "iMessage;+;chat222", 43, "Something else", "chat222", list(reversed(MEMBERS))),  # same people
        (5, "iMessage;+;chat333", 43, "Friends", "chat333", MEMBERS[:2]),  # some of them: allowed
        (6, "iMessage;-;+15550000001", 45, None, "+15550000001", MEMBERS[:1]),  # a member, one-to-one
    ]
    handles = {h: i for i, h in enumerate(sorted({h for c in chats for h in c[5]}), 1)}
    db.executemany("insert into handle values (?, ?)", [(i, h) for h, i in handles.items()])
    for rowid, guid, style, name, ident, members in chats:
        db.execute("insert into chat values (?, ?, ?, ?, ?)", (rowid, guid, style, name, ident))
        db.executemany("insert into chat_handle_join values (?, ?)",
                       [(rowid, handles[h]) for h in members])
    db.commit()
    db.close()


class RefusedChats(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "chat.db"
        fake_db(path)
        self.sent = []
        for target, value in (
            ("CHAT_DB", str(path)),
            ("_osascript", lambda script, *args: self.sent.append(args) or ""),
            ("_await_outcome", lambda *a, **k: {"message_id": 1, "status": "delivered"}),
        ):
            patcher = mock.patch.object(chatdb, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def assertRefused(self, **kwargs):
        with self.assertRaises(chatdb.RefusedChat) as caught:
            chatdb.send_message(text="hi", **kwargs)
        self.assertIn("refused", str(caught.exception))
        self.assertIn("standing instruction", str(caught.exception))
        self.assertEqual(self.sent, [], "nothing may reach AppleScript")

    def test_refused_by_chat_id(self):
        self.assertRefused(chat_id=1)

    def test_refused_with_files_before_any_file_goes(self):
        with tempfile.NamedTemporaryFile() as f:
            with self.assertRaises(chatdb.RefusedChat):
                chatdb.send_message(chat_id=1, files=[f.name])
        self.assertEqual(self.sent, [])

    def test_refused_when_the_thread_is_split_into_another_row(self):
        self.assertRefused(chat_id=2)

    def test_refused_for_another_conversation_with_its_name(self):
        self.assertRefused(chat_id=3)

    def test_refused_for_a_group_of_exactly_its_members(self):
        self.assertRefused(chat_id=4)

    def test_refused_when_to_names_it(self):
        for to in (REFUSED, f"iMessage;+;{REFUSED}", NAME, NAME.lower(), f" {NAME} "):
            with self.subTest(to=to):
                self.assertRefused(to=to)
                with self.assertRaises(chatdb.RefusedChat):
                    chatdb.send_message(text="hi", to=to, service="iMessage")
                self.assertEqual(self.sent, [])

    def test_last_moment_check_on_the_applescript_call(self):
        for guid in (f"iMessage;+;{REFUSED}", f"any;+;{REFUSED}", "iMessage;+;chat222"):
            with self.subTest(guid=guid), self.assertRaises(chatdb.RefusedChat):
                chatdb._send_to_chat(guid, "hi", "text")
        self.assertEqual(self.sent, [])

    def test_other_conversations_still_send(self):
        chatdb.send_message(text="hi", chat_id=5)
        chatdb.send_message(text="hi", to="+15550000001")  # a member's own thread
        chatdb.send_message(text="hi", to="member@example.com")  # no thread yet: by handle
        self.assertEqual([a[0] for a in self.sent],
                         ["iMessage;+;chat333", "iMessage;-;+15550000001", "member@example.com"])


if __name__ == "__main__":
    unittest.main()

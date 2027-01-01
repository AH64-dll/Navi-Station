"""Computer use in Navi OS: what the PC checks and what the guest makes of a view."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import computer
import guest_desktop

PROJECT = "prj-0123abcd"


class Host(unittest.TestCase):
    def serve(self, request, *replies):
        sent, log, replies = [], [], list(replies)

        def ask(message, timeout):
            sent.append(message)
            return replies.pop(0)
        return computer.serve(ask, PROJECT, "shop", request, log.append), sent, log

    def test_only_known_fields_reach_the_guest(self):
        for bad in (dict(project="prj-89abcdef"), dict(op="run"), dict(screen="../x"), dict(view=True), dict(open=["ls"]),
                    dict(close=1), dict(open="x" * 70000), []):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(ValueError):
                computer.check(bad)
        request = dict(screen="a-1", view=2, actions=[dict(click=dict(row=1))], image=False)
        self.assertEqual(computer.check(request), request)

    def test_the_guest_program_is_sent_when_it_is_missing(self):
        shown = dict(text="Current view 1", image="QUJD", mime="image/jpeg")
        reply, sent, _ = self.serve(dict(open="xterm"), dict(missing=True), dict(ready=True), shown)
        self.assertEqual([m["op"] for m in sent], ["screen", "screen-start", "screen"])
        self.assertIn("class Screen", sent[1]["code"])
        self.assertEqual((sent[2]["project"], sent[2]["folder"]), (PROJECT, "shop"))
        self.assertEqual(reply, dict(shown, failed=False))

    def test_the_history_has_the_steps_but_no_typed_text(self):
        actions = [dict(set=dict(name="Password", value="hunter2")), dict(type=dict(row=3, value="hunter2")),
                   dict(insert="hunter2"), dict(set="hunter2"), dict(click=dict(name="Sign in"))]
        _, _, log = self.serve(dict(view=1, actions=actions), dict(text="no", failed=True))
        self.assertNotIn("hunter2", json.dumps(log))
        self.assertEqual(log[0]["script"], '[screen main]; set "Password"; type 3; insert; set; click "Sign in"')
        self.assertEqual((log[0]["id"], log[1]["exit"]), (log[1]["id"], 1))
        self.assertEqual(self.serve(dict(), dict(text="seen"))[2], [])

    def test_a_guest_cannot_send_something_else_as_an_image(self):
        for image, mime in (("QUJD", "text/html"), ("<script>", "image/png"), (5, "image/png")):
            reply, _, _ = self.serve({}, dict(text="x", image=image, mime=mime))
            self.assertEqual(reply, dict(text="x", failed=False))


class Guest(unittest.TestCase):
    def test_rows_without_information_are_left_out(self):
        text = ('Current view 3\n- [0] frame "Shop"\n - [1] panel "" @(1,2) 3x4\n'
                '  - label = "Name \ufffc"\n  - static = "Name "\n'
                '  - static = "\n"\n  - [2] entry "Name" value="a"\n'
                '  - [3] button "Back" [enabled=false actions=[doDefault,showContextMenu]]')
        self.assertEqual(guest_desktop.tidy(text), (
            'Current view 3\n- [0] frame "Shop"\n  - static = "Name "\n'
            '  - [2] entry "Name" value="a"\n  - [3] button "Back" [disabled]'))
        long = guest_desktop.tidy("\n".join(f'- [{n}] link "{n}"' for n in range(5000)))
        self.assertLess(len(long), guest_desktop.ROWS + 200)
        self.assertIn("Use query", long)

    def test_a_dropdown_is_not_set_to_what_it_already_has(self):
        view = ('  - [4] combo box "Size" expanded=false\n  - [7] combo box "Color" expanded=false\n'
                '  - [9] combo box "Unit" value="kg"')
        boxes = guest_desktop.match_boxes(view, [("Size", "Small"), ("Color", "")])
        self.assertEqual(boxes, {4: ("Size", "Small"), 7: ("Color", "")})

        def steps(*pairs):
            return [dict(set=dict(target, value=value)) for target, value in pairs]
        size, color = dict(name="Size"), dict(row=7)
        kept, note = guest_desktop.skip_chosen(steps((size, "Small"), (color, "Red")), boxes)
        self.assertEqual(kept, steps((color, "Red")))
        self.assertIn('"Size" already was "Small"', note)
        # Going back needs both steps, and repeating needs only one.
        for values, left in ((("Large", "Small"), 2), (("Large", "Large"), 1)):
            self.assertEqual(len(guest_desktop.skip_chosen(steps(*[(size, v) for v in values]), boxes)[0]), left)
        # An earlier step may have changed the dropdown, so the rest waits until the agent has looked.
        for first in (dict(click=dict(name="Reset")), steps((color, "Red"))[0]):
            kept, note = guest_desktop.skip_chosen([first, *steps((size, "Small")), dict(click=dict(name="Send"))], boxes)
            self.assertEqual(kept, [first])
            self.assertIn("Stopped before step 2", note)
        name = dict(set=dict(name="Name", value="Mona"))
        self.assertEqual(guest_desktop.skip_chosen([name, *steps((size, "Small"))], boxes)[0], [name])
        other = [dict(click=dict(row=4)), "wrong", dict(set=dict(name="Name", value="Small"))]
        self.assertEqual(guest_desktop.skip_chosen(other, boxes), (other, ""))

    def test_uncertain_dropdowns_are_left_alone(self):
        view = '- [1] combo box "Size" x\n- [2] combo box "Size" x\n- [3] combo box "Color" x'
        same = [("Size", "S"), ("Size", "L"), ("Color", "Red")]
        self.assertEqual(guest_desktop.match_boxes(view, same)[2], ("Size", "L"))
        self.assertEqual(guest_desktop.match_boxes(view, [*same, ("Hidden", "x")]), {3: ("Color", "Red")})
        boxes = guest_desktop.match_boxes(view, same)
        step = [dict(set=dict(name="Size", value="S"))]
        self.assertEqual(guest_desktop.skip_chosen(step, boxes), (step, ""))

    def test_the_pinned_driver_is_the_one_in_the_lock(self):
        lock = json.loads((Path(__file__).resolve().parents[1] / "navi-os/upstream.lock").read_text())
        pinned = lock["pinned_components"]["cua_driver"]
        self.assertEqual((pinned["version"], pinned["url"], pinned["sha256"]),
                         (guest_desktop.VERSION, guest_desktop.URL, guest_desktop.SHA256))


if __name__ == "__main__":
    unittest.main()

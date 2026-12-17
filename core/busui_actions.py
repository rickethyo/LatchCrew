"""LatchCrew terminal console behaviour: reply picker, approval form, message filter, thread view.
busui.py imports this; styling lives in busui.tcss (Gemini). Everything posts through bus.post, so the same rules apply
as for typed commands. Nothing here closes an ask unless the owner picked it."""
import types
import bus
from bus_actions import (AGENTS, EXPIRY, DEFAULT_EXPIRY_H, APPROVAL_WORDS, asks_waiting_on_owner, parse_reply_line, send_reply,
                         approval_ask, expiry_iso, approval_problem_text, send_approval, parse_filter, matches, describe_filter)
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Select, Static
from textual.widgets.option_list import Option

# ---------- screens ----------
class ReplyPicker(ModalScreen):
    """Shown when the owner writes to an agent that has open asks waiting on him: pick which ones this answers."""
    BINDINGS = [("escape", "cancel", "Cancel")]
    def __init__(self, letter, kind, text, asks):
        super().__init__(); self.letter, self.kind, self.text, self.asks = letter, kind, text, asks
        self.chosen = set()
    def compose(self) -> ComposeResult:
        with Vertical(id="reply-box", classes="dialog"):
            yield Static(Text.assemble(("Reply to ", "bold"), (bus.NAMES[self.letter], "bold"),
                                       f" ({'FYI' if self.kind == 'fyi' else 'ask'})"), classes="dialog-title")
            yield Static(Text(self.text), id="reply-text", classes="dialog-quote")
            yield Static("Which of its questions does this answer? Space or click to tick; ticked ones close.",
                         classes="dialog-help")
            ol = OptionList(id="reply-asks")
            for m in self.asks: ol.add_option(Option(self.row(m), id=m.id))
            yield ol
            with Horizontal(classes="dialog-buttons"):
                yield Button("Send, close ticked", id="send-close", variant="primary")
                yield Button("Send, close none", id="send-none")
                yield Button("Cancel (Esc)", id="cancel")
    def row(self, m):
        mark = "[x]" if m.id in self.chosen else "[ ]"
        return Text.assemble((f"{mark} ", "bold"), (f"{m.id} ", "bold"), m.first[5:120], (f"  {m.when[5:16]}Z", "dim"))
    def on_mount(self):
        ol = self.query_one("#reply-asks", OptionList); ol.focus()
        if self.asks: ol.highlighted = 0
    def toggle(self, i):
        self.chosen ^= {i}
        ol = self.query_one("#reply-asks", OptionList); keep = ol.highlighted
        ol.clear_options()
        for m in self.asks: ol.add_option(Option(self.row(m), id=m.id))
        ol.highlighted = keep
    def on_option_list_option_selected(self, ev): self.toggle(ev.option.id)
    def on_key(self, ev):
        if ev.key == "space":
            ol = self.query_one("#reply-asks", OptionList)
            if ol.highlighted is not None: self.toggle(self.asks[ol.highlighted].id); ev.stop()
    def action_cancel(self): self.dismiss(None)
    def on_button_pressed(self, ev):
        if ev.button.id == "cancel": self.dismiss(None)
        else: self.dismiss([m.id for m in self.asks if m.id in self.chosen] if ev.button.id == "send-close" else [])

class ApproveForm(ModalScreen):
    """F2: an approval names one agent, one action, one target and an expiry."""
    BINDINGS = [("escape", "cancel", "Cancel")]
    def __init__(self, letter=None, msgs=None):
        super().__init__(); self.letter, self.msgs = letter, msgs or []
    def compose(self) -> ComposeResult:
        with Vertical(id="approve-box", classes="dialog"):
            yield Static(Text("Approve", style="bold"), classes="dialog-title")
            yield Static("One agent, one action, one target. It expires, and you can /revoke it.", classes="dialog-help")
            yield Select([(bus.NAMES[x], x) for x in AGENTS], prompt="Agent", id="ap-agent",
                         **({"value": self.letter} if self.letter else {}))
            yield Select([(a, a) for a in bus.ACTIONS], prompt="Action", id="ap-action")
            yield Input(placeholder="What it covers: PR 351 · commit 27bda14d · build 12 on my phone", id="ap-target")
            yield Select([(n, h) for n, h in EXPIRY], value=DEFAULT_EXPIRY_H, id="ap-expiry", allow_blank=False)
            yield Static("", id="ap-answers")
            yield Static("", id="ap-error", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Approve", id="ap-send", variant="success")
                yield Button("Cancel (Esc)", id="cancel")
    def on_mount(self): self.show_answers(); self.query_one("#ap-agent" if not self.letter else "#ap-action").focus()
    def value(self, sel):
        """The picked value, or None while blank (the blank sentinel's name differs between textual versions)."""
        v = self.query_one(sel, Select).value
        ok = {"#ap-agent": tuple(AGENTS), "#ap-action": bus.ACTIONS, "#ap-expiry": tuple(h for _, h in EXPIRY)}[sel]
        return v if isinstance(v, (str, int)) and v in ok else None
    def answers(self):
        x = self.value("#ap-agent")
        return approval_ask(x, self.msgs) if x else None
    def show_answers(self):
        a = self.answers()
        self.query_one("#ap-answers", Static).update(Text(f"Also answers and closes {a}." if a else "", style="italic"))
    def on_select_changed(self, ev):
        if ev.select.id == "ap-agent": self.show_answers()
    def action_cancel(self): self.dismiss(None)
    def on_input_submitted(self, ev): self.submit()
    def on_button_pressed(self, ev):
        if ev.button.id == "cancel": self.dismiss(None)
        else: self.submit()
    def submit(self):
        x, action, target = self.value("#ap-agent"), self.value("#ap-action"), self.query_one("#ap-target", Input).value
        bad = approval_problem_text(x or "", action or "", target)
        if bad: self.query_one("#ap-error", Static).update(bad); return
        self.dismiss(types.SimpleNamespace(letter=x, action=action, target=target,
                                           hours=self.value("#ap-expiry") or DEFAULT_EXPIRY_H, answers=self.answers()))

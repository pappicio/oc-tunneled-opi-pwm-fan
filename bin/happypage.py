"""A page on the touchscreen that the plugin fills by itself (oc_page.lua of the API Server draws it). The same file in every
plugin that uses it: happyscreen.py is the way to the screen, screen.py what this plugin shows.

parts(): {id: (kind, text, more)}, in their order. kind: "bar", "slider" ("min", "max", "format"), "switch", "button", "text" or
         "graph" ("series": see oc_page.lua). more: "colour"; "confirm", a text: two taps, for a switch only to turn it off.
values(): {id: value}, what each kind shows. hidden(): the ids that make no sense now. first(): ticked at the start. line(): (text, colour).
tap(id, value): what a tap does; ValueError is told to who tapped. What takes time goes through later()."""
import threading
import time

from happyscreen import HappyScreen

SAID = 12.0         # s that a result stays


class HappyPage(HappyScreen):
    def __init__(self, page, key, agent, version, path, printer, moonraker, log, stop, port=8765):
        self.said, self.said_at, self.busy = ("", "dim"), -99.0, ""
        super().__init__(page, key, agent, version, path, printer, moonraker, lambda x: x in self.parts(), self.answer_page, log, stop, port)

    def first(self):
        """What is ticked when the page is turned on the first time."""
        return list(self.parts())

    def hidden(self):
        return []

    def set(self, data):
        if data.get("on") is True and "items" not in data and not self.now["items"]:
            data = dict(data, items=self.first())
        return super().set(data)

    def for_web(self, choice):
        return dict(choice, parts=[{"id": i, "text": p[1]} for i, p in self.parts().items()])

    def answer_page(self, method, asked):
        parts = {i: p for i, p in self.parts().items() if i in self.now["items"]}
        if method == "tap":
            part, value = parts.get(asked.get("id")), asked.get("value")
            if part is None or part[0] not in ("switch", "slider", "button"):
                raise ValueError("Not one of the ticked ones")
            if part[0] == "switch" and not isinstance(value, bool):
                raise ValueError("On or off?")
            if part[0] == "slider":
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not part[2]["min"] <= value <= part[2]["max"]:
                    raise ValueError("Not a value for this")
            self.log("touchscreen: %s%s" % (asked["id"], (" on" if value else " off") if part[0] == "switch" else " %g" % value if part[0] == "slider" else ""))
            self.said_at = -99.0
            try:
                self.tap(asked["id"], value)
            except ValueError as e:         # said until it can be read; the next answer puts back the old value
                self.said, self.said_at = (str(e), "danger"), time.monotonic()
        elif method not in ("state", "buttons"):
            raise ValueError("Unknown request")
        text, colour = (self.busy, "accent") if self.busy else self.said if time.monotonic() - self.said_at < SAID else self.line()
        out = {"rev": self.label(), "line": {"text": text, "colour": colour}, "values": self.values(), "hidden": self.hidden()}
        if method == "buttons":
            out["items"] = [dict(id=i, kind=kind, text=text, **more) for i, (kind, text, more) in parts.items()]
        return out

    def later(self, busy, work):
        """work() -> (text, colour), in the background: the page asks again by itself."""
        with self.lock:
            if self.busy:
                return
            self.busy = busy

        def run():
            try:
                said = work()
            except Exception as e:
                said = (str(e)[:160] or type(e).__name__, "danger")
            self.said, self.said_at, self.busy = said, time.monotonic(), ""
        threading.Thread(target=run, daemon=True).start()

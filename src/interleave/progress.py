"""Optional terminal feedback; result data stays on stdout and in artifacts."""
import sys


class Progress:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.checks = 0

    def note(self, message):
        if self.enabled:
            print("[interleave] " + message, file=sys.stderr, flush=True)

    def __call__(self, event):
        if not self.enabled:
            return
        phase = event.get("phase", "trial")
        if phase == "replay_attempt_started":
            self.note(f"Replay attempt {event['attempt']} started")
        elif phase == "replay_attempt_completed":
            outcome = "reproduced" if event["reproduced"] else f"not reproduced (execution {event['trial']['status']})"
            self.note(f"Replay attempt {event['attempt']}: {outcome}")
        elif phase == "search":
            self.note(f"Search trial {event['trial_number']}, k={event['bound']}: execution {event['trial']['status']}")
        elif phase.startswith("reduce"):
            self.checks += 1
            self.note(f"Reduction check {self.checks}: removal {'accepted' if event['accepted'] else 'not accepted'}")

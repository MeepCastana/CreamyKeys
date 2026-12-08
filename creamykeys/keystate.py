"""Pure key-press bookkeeping: decides which key events should make a sound.

Keys are tracked by virtual-key code, never by name. Names change with
modifiers (Shift+a reports "A" on key-down and "a" on key-up), which used to
leave keys stuck in the "held" set forever so they never played again.
"""

# Windows virtual-key codes
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_CAPITAL = 0x14
VK_SPACE = 0x20
VK_DELETE = 0x2E
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_LSHIFT, VK_RSHIFT = 0xA0, 0xA1
VK_LCONTROL, VK_RCONTROL = 0xA2, 0xA3
VK_LMENU, VK_RMENU = 0xA4, 0xA5

MODIFIERS = frozenset({
    VK_SHIFT, VK_CONTROL, VK_MENU, VK_CAPITAL, VK_LWIN, VK_RWIN,
    VK_LSHIFT, VK_RSHIFT, VK_LCONTROL, VK_RCONTROL, VK_LMENU, VK_RMENU,
})

# Sound kinds understood by the audio engine
KEY, SPACE, BACKSPACE, ENTER, MODIFIER = "key", "space", "backspace", "enter", "modifier"


def classify(vk: int) -> str:
    """Map a virtual-key code to the kind of sound it should make."""
    if vk == VK_SPACE:
        return SPACE
    if vk in (VK_BACK, VK_DELETE):
        return BACKSPACE
    if vk == VK_RETURN:
        return ENTER
    if vk in MODIFIERS:
        return MODIFIER
    return KEY


class KeyState:
    """Filters auto-repeat while self-healing from lost key-up events.

    Windows can drop key-ups (lock screen, UAC prompts, focus moving to an
    elevated window). A key-down for a key we think is held counts as
    auto-repeat only if we saw that key recently; auto-repeat refreshes the
    timestamp every ~30 ms, so a stale entry (older than ``repeat_timeout``)
    must be a real new press after a lost key-up.
    """

    def __init__(self, repeat_timeout: float = 1.2):
        self.repeat_timeout = repeat_timeout
        self._held = {}  # vk -> monotonic time of last down event

    def down(self, vk: int, now: float) -> bool:
        """Record a key-down. Returns True if it should play a sound."""
        last = self._held.get(vk)
        self._held[vk] = now
        return last is None or (now - last) > self.repeat_timeout

    def up(self, vk: int) -> None:
        self._held.pop(vk, None)

    def reset(self) -> None:
        self._held.clear()

    @property
    def held_count(self) -> int:
        return len(self._held)

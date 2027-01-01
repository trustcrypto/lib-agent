"""The confirmation notice reaches the user when the agent runs in the background."""
# pylint: disable=protected-access,attribute-defined-outside-init,missing-docstring
# pylint: disable=use-implicit-booleaness-not-comparison,too-few-public-methods
import io
import os
import stat
import sys
import time

import pytest

from ..device import onlykey, ui

FAKE_PINENTRY = '''#!/bin/sh
# Records what it is told; MESSAGE blocks like a window waiting to be closed.
echo "OK ready"
while read line; do
  echo "$line" >> "{log}"
  case "$line" in
    MESSAGE*) sleep 30 ;;
    *) echo "OK" ;;
  esac
done
'''


class Identity:
    def to_string(self):
        return '<ssh://test@example>'


pytest.importorskip('onlykey')  # the challenge code comes from python-onlykey


class RecordingUI:
    def __init__(self):
        self.shown = []
        self.closed = 0

    def show_message(self, title, text):
        self.shown.append((title, text))

        def close():
            self.closed += 1
        return close


def code(dev, request=b'request'):
    return '{} {} {}'.format(*dev._defs.challenge_code(request, duo=False))


def device(ui_obj):
    dev = onlykey.OnlyKey.__new__(onlykey.OnlyKey)  # no device needed
    dev.caps = None
    if ui_obj is not None:
        dev.ui = ui_obj
    return dev


class Stream(io.StringIO):
    def __init__(self, tty):
        super().__init__()
        self._tty = tty

    def isatty(self):
        return self._tty


def test_background_agent_shows_the_code_through_the_ui(monkeypatch):
    err = Stream(tty=False)
    monkeypatch.setattr(sys, 'stderr', err)
    shown = RecordingUI()
    dev = device(shown)
    dev._challenge(b'request', Identity())
    assert 'enter ' + code(dev) in err.getvalue()
    assert len(shown.shown) == 1 and 'enter ' + code(dev) in shown.shown[0][1]
    dev._close_notice()
    dev._close_notice()
    assert shown.closed == 1


def test_terminal_agent_only_prints(monkeypatch):
    err = Stream(tty=True)
    monkeypatch.setattr(sys, 'stderr', err)
    shown = RecordingUI()
    dev = device(shown)
    dev._challenge(b'request', Identity())
    assert 'enter ' + code(dev) in err.getvalue() and shown.shown == []


def test_notice_can_be_turned_off_and_needs_no_ui(monkeypatch):
    monkeypatch.setattr(sys, 'stderr', Stream(tty=False))
    device(None)._challenge(b'request', Identity())
    monkeypatch.setenv('ONLYKEY_AGENT_NOTICE', '0')
    shown = RecordingUI()
    device(shown)._challenge(b'request', Identity())
    assert shown.shown == []


def test_notice_comes_down_when_the_operation_ends(monkeypatch):
    monkeypatch.setattr(sys, 'stderr', Stream(tty=False))
    shown = RecordingUI()

    class Dev(onlykey.OnlyKey):
        @onlykey._takes_notice_down
        def works(self):
            self._challenge(b'request', Identity())
            return 'done'

        @onlykey._takes_notice_down
        def fails(self):
            self._challenge(b'request', Identity())
            raise RuntimeError('refused')

    dev = Dev.__new__(Dev)
    dev.caps, dev.ui = None, shown
    assert dev.works() == 'done'
    assert shown.closed == 1
    with pytest.raises(RuntimeError):
        dev.fails()
    assert shown.closed == 2


def make_ui(tmpdir, options):
    log = tmpdir.join('pinentry.log')
    script = tmpdir.join('pinentry')
    script.write(FAKE_PINENTRY.format(log=log))
    os.chmod(str(script), os.stat(str(script)).st_mode | stat.S_IEXEC)
    obj = ui.UI.__new__(ui.UI)
    obj.pin_entry_binary = str(script)
    obj.options_getter = lambda: options
    return obj, log


@pytest.mark.skipif(sys.platform == 'win32', reason='needs /bin/sh')
def test_message_goes_to_the_terminal_gnupg_named(tmpdir, monkeypatch):
    tty = tmpdir.join('tty')
    tty.write('')
    obj, log = make_ui(tmpdir, [b'ttyname=/dev/' + b'fake'])
    opened = []
    real_open = open

    def fake_open(path, *args, **kwargs):
        if path == '/dev/fake':
            opened.append(path)
            return real_open(str(tty), *args, **kwargs)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr('builtins.open', fake_open)
    close = obj.show_message('OnlyKey', 'enter 2 4 6')
    close()
    assert opened == ['/dev/fake']
    assert 'enter 2 4 6' in tty.read()
    assert not log.check()  # pinentry was not started


@pytest.mark.skipif(sys.platform == 'win32', reason='needs /bin/sh')
def test_message_window_opens_without_blocking_and_closes(tmpdir):
    obj, log = make_ui(tmpdir, [b'display=:0'])
    started = time.time()
    close = obj.show_message('OnlyKey', 'enter 2 4 6')
    assert time.time() - started < 5, 'showing the message waited for the window'
    for _ in range(50):
        if log.check() and 'MESSAGE' in log.read():
            break
        time.sleep(0.05)
    said = log.read()
    assert 'SETTITLE OnlyKey' in said and 'SETDESC enter 2 4 6' in said
    assert 'OPTION display=:0' in said and said.rstrip().endswith('MESSAGE')
    started = time.time()
    close()
    assert time.time() - started < 5


def test_a_missing_pinentry_is_not_an_error(tmpdir):
    obj = ui.UI.__new__(ui.UI)
    obj.pin_entry_binary = str(tmpdir.join('no-such-pinentry'))
    obj.options_getter = lambda: []
    obj.show_message('OnlyKey', 'enter 2 4 6')()

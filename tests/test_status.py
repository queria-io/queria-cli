import io
import time

from queria import status


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_a_step_off_a_terminal_names_the_stage_once():
    out = io.StringIO()
    with status.step("Publishing", stream=out):
        pass
    assert out.getvalue() == "Publishing...\n"


def test_a_step_on_a_terminal_ends_with_how_long_it_took():
    out = Terminal()
    with status.step("Publishing", stream=out):
        time.sleep(1.2)
    assert out.getvalue().endswith("\r\033[KPublishing... 1s\n")


def test_waiting_off_a_terminal_writes_nothing():
    out = io.StringIO()
    with status.waiting("Running the query", delay=0, stream=out):
        time.sleep(0.1)
    assert out.getvalue() == ""


def test_waiting_for_a_quick_block_writes_nothing():
    out = Terminal()
    with status.waiting("Running the query", delay=1, stream=out):
        pass
    assert out.getvalue() == ""


def test_waiting_for_a_slow_block_counts_then_clears_the_line():
    out = Terminal()
    with status.waiting("Running the query", delay=0, stream=out):
        time.sleep(0.2)
    text = out.getvalue()
    assert text.startswith("\rRunning the query... 0s")
    assert text.endswith("\r\033[K")

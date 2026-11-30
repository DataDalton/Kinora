"""Host CPU and disk load readers, fed fixture /proc text from temporary files."""

import pytest

from app.services.mesh import globalserve, hostload

DISK_LINE = "   8       {minor} {name} 1 0 0 0 0 0 0 0 0 {ticks} 0\n"


def diskLine(name, ticks, minor=0):
    return DISK_LINE.format(minor=minor, name=name, ticks=ticks)


def test_cpu_sample_counts_idle_and_io_wait_as_not_busy(tmp_path):
    stat = tmp_path / "stat"
    stat.write_text("cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 2 3 4 5 6 7 8\n")
    assert hostload.cpuSample(str(stat)) == [150.0, 1000.0]


@pytest.mark.parametrize(
    "text",
    ["", "intr 1 2 3\n", "cpu  a b c d e\n", "cpu  1 2 3\n"],
    ids=["empty", "no cpu line first", "not numbers", "too few fields"],
)
def test_cpu_sample_of_unreadable_text_is_none(tmp_path, text):
    stat = tmp_path / "stat"
    stat.write_text(text)
    assert hostload.cpuSample(str(stat)) is None


def test_cpu_sample_of_a_missing_file_is_none(tmp_path):
    assert hostload.cpuSample(str(tmp_path / "none")) is None


def test_disk_sample_leaves_out_partitions_and_virtual_devices(tmp_path):
    disks = tmp_path / "diskstats"
    disks.write_text(
        diskLine("sda", 1000)
        + diskLine("sda1", 999999, minor=1)
        + diskLine("loop0", 999999)
        + diskLine("ram0", 999999)
        + diskLine("zram0", 999999)
        + diskLine("sr0", 999999)
        + diskLine("nvme0n1", 500)
        + diskLine("nvme0n1p1", 999999, minor=1)
        + diskLine("mmcblk0", 10)
        + diskLine("mmcblk0p1", 999999, minor=1)
    )
    sample = hostload.diskSample(str(disks), now=100.0)
    assert sorted(sample["devices"]) == ["mmcblk0", "nvme0n1", "sda"]
    assert sample["t"] == 100000.0


def test_disk_sample_of_a_missing_or_empty_file_is_none(tmp_path):
    assert hostload.diskSample(str(tmp_path / "none")) is None
    empty = tmp_path / "diskstats"
    empty.write_text(diskLine("loop0", 5) + "short line\n")
    assert hostload.diskSample(str(empty)) is None


def test_disk_busy_is_the_busiest_disk_share(tmp_path):
    disks = tmp_path / "diskstats"
    disks.write_text(diskLine("sda", 1000) + diskLine("nvme0n1", 500))
    first = hostload.diskSample(str(disks), now=100.0)
    disks.write_text(diskLine("sda", 1250) + diskLine("nvme0n1", 1400))
    second = hostload.diskSample(str(disks), now=101.0)
    assert abs(hostload.diskBusy(first, second) - 0.9) < 1e-9
    assert hostload.diskBusy(None, second) is None, "no load without a previous sample"
    assert hostload.diskBusy(second, second) is None, "no load when the clock did not move"
    assert hostload.diskBusy({"t": 1}, second) is None, "a damaged sample gives no load"


def test_cpu_busy_share_from_two_samples():
    assert abs(globalserve.busyShare([100, 1000], [150, 1100]) - 0.5) < 1e-9
    assert globalserve.busyShare(None, [1, 2]) is None
    assert globalserve.busyShare([100, 1000], [50, 900]) is None, "counters that went back give no share"
    assert globalserve.busyShare([0, 0], [300, 100]) == 1.0, "the share is at most one"


def test_the_container_reads_live_cpu_counters():
    live = hostload.cpuSample()
    assert live is not None and live[1] > 0

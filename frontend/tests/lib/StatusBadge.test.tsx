import { render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import {
	DownloadStatusBadge,
	MediaStatusBadge,
	downloadStatusLabel,
	mediaStatusInfo,
} from "@/components/StatusBadge";

describe("download status badges", () => {
	test("one label per status", () => {
		expect(downloadStatusLabel("processing")).toBe("Importing");
		expect(downloadStatusLabel("import_failed")).toBe("Import failed");
		expect(downloadStatusLabel("pending")).toBe("Pending");
		expect(downloadStatusLabel("some_new_state")).toBe("Some new state");
	});

	test("renders the label", () => {
		render(<DownloadStatusBadge status="import_failed" />);
		expect(screen.getByText("Import failed")).toBeTruthy();
	});
});

describe("media status badges", () => {
	test("a file means downloaded", () => {
		expect(mediaStatusInfo("wanted", true).label).toBe("Downloaded");
		expect(mediaStatusInfo("wanted").label).toBe("Wanted");
	});

	test("an unlisted status keeps its own name", () => {
		expect(mediaStatusInfo("missing").label).toBe("Missing");
		render(<MediaStatusBadge status="missing" size="large" />);
		expect(screen.getByText("Missing")).toBeTruthy();
		expect(screen.queryByText("Ended")).toBeNull();
	});
});

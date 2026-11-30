import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import FilePicker from "@/components/FilePicker";

const backup = new File(["{}"], "mesh-backup.json", {
	type: "application/json",
});

function renderPicker(file: { name: string; size: number } | null = null) {
	const onFile = vi.fn();
	const { container } = render(
		<FilePicker
			accept=".json"
			file={file}
			placeholder="Choose a backup"
			onFile={onFile}
		/>,
	);
	const input = container.querySelector(
		"input[type=file]",
	) as HTMLInputElement;
	return { onFile, input, zone: container.querySelector("label")! };
}

describe("FilePicker", () => {
	test("shows the prompt until a file is chosen", () => {
		renderPicker();
		expect(screen.getByText("Choose a backup")).toBeTruthy();
		expect(
			screen.getByText("Click to browse or drop a file here"),
		).toBeTruthy();
	});

	test("reports a file chosen in the browse dialog", () => {
		const { onFile, input } = renderPicker();
		expect(input.accept).toBe(".json");
		fireEvent.change(input, { target: { files: [backup] } });
		expect(onFile).toHaveBeenCalledWith(backup);
	});

	test("reports a file dropped onto it", () => {
		const { onFile, zone } = renderPicker();
		fireEvent.dragOver(zone, { dataTransfer: { files: [backup] } });
		fireEvent.drop(zone, { dataTransfer: { files: [backup] } });
		expect(onFile).toHaveBeenCalledWith(backup);
	});

	test("shows the chosen file's name and size", () => {
		renderPicker({ name: "mesh-backup.json", size: 2048 });
		expect(screen.getByText("mesh-backup.json")).toBeTruthy();
		expect(screen.getByText("2 KB")).toBeTruthy();
	});
});

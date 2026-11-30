import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";

const OPTIONS: SelectOption<string>[] = [
	{ value: "auto", label: "Automatic" },
	{ value: "custom", label: "Custom", description: "Set each cap by hand" },
	{ value: "off", label: "Off", disabled: true },
	{ value: "manual", label: "Manual" },
];

function renderDropdown(value = "auto", onChange = vi.fn()) {
	render(
		<SelectDropdown
			value={value}
			options={OPTIONS}
			onChange={onChange}
			ariaLabel="Mode"
		/>,
	);
	return { onChange, button: screen.getByRole("button", { name: "Mode" }) };
}

// Keeps the chosen value in state, the way every caller of the dropdown does.
function Controlled({ onChange }: { onChange: (value: string) => void }) {
	const [value, setValue] = useState("auto");
	return (
		<SelectDropdown
			value={value}
			options={OPTIONS}
			onChange={(next) => {
				setValue(next);
				onChange(next);
			}}
			ariaLabel="Mode"
		/>
	);
}

describe("SelectDropdown", () => {
	test("shows the selected label and keeps the list closed at first", () => {
		const { button } = renderDropdown("custom");
		expect(button.textContent).toContain("Custom");
		expect(button.getAttribute("aria-expanded")).toBe("false");
		expect(screen.queryByRole("listbox")).toBeNull();
	});

	test("shows the placeholder when the value matches no option", () => {
		const { button } = renderDropdown("missing");
		expect(button.textContent).toContain("Select");
	});

	test("opens a list of every option with the selected one marked", () => {
		const { button } = renderDropdown("custom");
		fireEvent.click(button);
		expect(button.getAttribute("aria-expanded")).toBe("true");
		const options = screen.getAllByRole("option");
		expect(options.map((option) => option.textContent)).toEqual([
			"Automatic",
			"CustomSet each cap by hand",
			"Off",
			"Manual",
		]);
		expect(options[1].getAttribute("aria-selected")).toBe("true");
		expect(options[2].getAttribute("aria-disabled")).toBe("true");
	});

	test("renders the list in a portal on the document body", () => {
		const { container } = render(
			<SelectDropdown
				value="auto"
				options={OPTIONS}
				onChange={vi.fn()}
				ariaLabel="Mode"
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Mode" }));
		const listbox = screen.getByRole("listbox");
		expect(container.contains(listbox)).toBe(false);
		expect(document.body.contains(listbox)).toBe(true);
	});

	test("choosing an option calls onChange and closes the list", () => {
		const { button, onChange } = renderDropdown();
		fireEvent.click(button);
		fireEvent.click(screen.getByRole("option", { name: "Manual" }));
		expect(onChange).toHaveBeenCalledWith("manual");
		expect(screen.queryByRole("listbox")).toBeNull();
	});

	test("choosing the current option does not call onChange", () => {
		const { button, onChange } = renderDropdown("auto");
		fireEvent.click(button);
		fireEvent.click(screen.getByRole("option", { name: "Automatic" }));
		expect(onChange).not.toHaveBeenCalled();
	});

	test("a disabled option cannot be chosen", () => {
		const { button, onChange } = renderDropdown();
		fireEvent.click(button);
		fireEvent.click(screen.getByRole("option", { name: "Off" }));
		expect(onChange).not.toHaveBeenCalled();
		expect(screen.getByRole("listbox")).toBeTruthy();
	});

	test("a disabled dropdown does not open", () => {
		render(
			<SelectDropdown
				value="auto"
				options={OPTIONS}
				onChange={vi.fn()}
				ariaLabel="Mode"
				disabled
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Mode" }));
		expect(screen.queryByRole("listbox")).toBeNull();
	});

	test("the arrow keys skip disabled options and Enter chooses", () => {
		const { button, onChange } = renderDropdown("custom");
		fireEvent.keyDown(button, { key: "ArrowDown" });
		expect(screen.getByRole("listbox")).toBeTruthy();
		const active = () =>
			document.getElementById(
				button.getAttribute("aria-activedescendant") ?? "",
			)?.textContent;
		expect(active()).toContain("Custom");
		fireEvent.keyDown(button, { key: "ArrowDown" });
		expect(active()).toBe("Manual");
		fireEvent.keyDown(button, { key: "ArrowUp" });
		expect(active()).toContain("Custom");
		fireEvent.keyDown(button, { key: "Enter" });
		expect(onChange).not.toHaveBeenCalled();
		expect(screen.queryByRole("listbox")).toBeNull();
	});

	test("Home and End move to the first and last enabled options", () => {
		const { button, onChange } = renderDropdown("custom");
		fireEvent.keyDown(button, { key: " " });
		fireEvent.keyDown(button, { key: "End" });
		fireEvent.keyDown(button, { key: " " });
		expect(onChange).toHaveBeenLastCalledWith("manual");
		fireEvent.keyDown(button, { key: "Enter" });
		fireEvent.keyDown(button, { key: "Home" });
		fireEvent.keyDown(button, { key: "Enter" });
		expect(onChange).toHaveBeenLastCalledWith("auto");
	});

	test("the shown label follows the chosen value", () => {
		const onChange = vi.fn();
		render(<Controlled onChange={onChange} />);
		const button = screen.getByRole("button", { name: "Mode" });
		fireEvent.click(button);
		fireEvent.click(screen.getByRole("option", { name: "Manual" }));
		expect(button.textContent).toContain("Manual");
	});

	test("Escape closes the list without choosing", () => {
		const { button, onChange } = renderDropdown();
		fireEvent.click(button);
		fireEvent.keyDown(document, { key: "Escape" });
		expect(screen.queryByRole("listbox")).toBeNull();
		expect(onChange).not.toHaveBeenCalled();
	});

	test("a click outside closes the list and a click inside does not", () => {
		const { button, onChange } = renderDropdown();
		fireEvent.click(button);
		fireEvent.mouseDown(screen.getByRole("listbox"));
		expect(screen.getByRole("listbox")).toBeTruthy();
		fireEvent.mouseDown(document.body);
		expect(screen.queryByRole("listbox")).toBeNull();
		expect(onChange).not.toHaveBeenCalled();
	});

	test("Tab closes the list", () => {
		const { button } = renderDropdown();
		fireEvent.click(button);
		fireEvent.keyDown(button, { key: "Tab" });
		expect(screen.queryByRole("listbox")).toBeNull();
	});

	test("is a button with a listbox, never a native select", () => {
		const { container } = render(
			<SelectDropdown
				value="auto"
				options={OPTIONS}
				onChange={vi.fn()}
				ariaLabel="Mode"
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Mode" }));
		expect(container.querySelector("select")).toBeNull();
		expect(document.querySelector("select")).toBeNull();
	});
});

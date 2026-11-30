import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import ProfileGroup from "@/app/media-profiles/components/groups/ProfileGroup";
import { createDefaultFormData } from "@/app/media-profiles/components/constants";
import {
	EMPTY_PROFILE_OPTIONS,
	type ProfileOptions,
} from "@/app/media-profiles/components/profileOptions";
import type { MediaProfileFormData } from "@/app/media-profiles/components/types";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), put: vi.fn() } }));

// The repack and replace choices as the options endpoint serves them.
const OPTIONS: ProfileOptions = {
	...EMPTY_PROFILE_OPTIONS,
	profile_choices: {
		...EMPTY_PROFILE_OPTIONS.profile_choices,
		repack_policy: [
			{
				value: "download",
				label: "Download Fixed Versions",
				description: "",
			},
			{ value: "prefer", label: "Prefer Only", description: "" },
			{ value: "ignore", label: "Ignore", description: "" },
		],
		upgrade_replace_policy: [
			{ value: "keep_old", label: "Keep Old", description: "" },
		],
	},
};

beforeEach(() => {
	vi.mocked(api.get).mockResolvedValue({ data: OPTIONS });
});

function makeForm(fields: Partial<MediaProfileFormData>) {
	return { ...createDefaultFormData("en"), name: "Test", ...fields };
}

function renderGeneral(
	fields: Partial<MediaProfileFormData>,
	setFormData = vi.fn(),
) {
	renderWithClient(
		<ProfileGroup
			formData={makeForm(fields)}
			setFormData={setFormData}
			activeTab="general"
		/>,
	);
	return setFormData;
}

describe("Repacks and propers setting", () => {
	test("offers the policies the API serves", async () => {
		renderGeneral({ repack_policy: "download" });
		for (const label of [
			"Download Fixed Versions",
			"Prefer Only",
			"Ignore",
		]) {
			expect(
				await screen.findByRole("button", { name: label }),
			).toBeTruthy();
		}
	});

	test("picking a policy puts it in the profile field", async () => {
		const setFormData = renderGeneral({ repack_policy: "download" });
		fireEvent.click(await screen.findByRole("button", { name: "Ignore" }));
		expect(setFormData.mock.calls[0][0].repack_policy).toBe("ignore");
	});

	test("the replace choice shows for fixed versions even with Auto Upgrade off", () => {
		renderGeneral({ upgrade_allowed: false, repack_policy: "download" });
		expect(screen.getByText("When Replacing a File")).toBeTruthy();
	});

	test("the replace choice hides when nothing replaces files", () => {
		renderGeneral({ upgrade_allowed: false, repack_policy: "prefer" });
		expect(screen.queryByText("When Replacing a File")).toBeNull();
	});

	test("a new profile takes the backend default policy", () => {
		const options: ProfileOptions = {
			...EMPTY_PROFILE_OPTIONS,
			profile_defaults: {
				...EMPTY_PROFILE_OPTIONS.profile_defaults,
				repack_policy: "ignore",
			},
		};
		expect(createDefaultFormData("en", options).repack_policy).toBe(
			"ignore",
		);
	});
});

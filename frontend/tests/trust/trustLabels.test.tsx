import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import TrustBadge from "@/components/TrustBadge";
import SafetyTemplateTab from "@/app/media-profiles/components/shared/SafetyTemplateTab";
import { createDefaultFormData } from "@/app/media-profiles/components/constants";
import { EMPTY_PROFILE_OPTIONS } from "@/app/media-profiles/components/profileOptions";
import type { TrustTemplates } from "@/lib/trustTemplates";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn() } }));
vi.mock("next/link", () => ({
	default: ({ children, href }: { children: unknown; href: string }) => (
		<a href={href}>{children as never}</a>
	),
}));

// Labels no frontend list holds, so any of them on screen came from the API.
const TRUST: TrustTemplates = {
	templates: [
		{
			value: "trusted",
			label: "Trusted-From-Api",
			description: "Trusted-Description-From-Api",
		},
		{
			value: "balanced",
			label: "Balanced-From-Api",
			description: "Balanced-Description-From-Api",
		},
	],
	default_for_new_profiles: "trusted",
	fallback_template: "open",
	sources: [{ key: "site", name: "Site-From-Api", tier: "balanced" }],
	uploader_categories: [
		{
			key: "indexer_trusted",
			name: "Indexer-Label-From-Api",
			description: "",
			trusted: true,
		},
		{
			key: null,
			name: "Unverified-From-Api",
			description: "",
			trusted: false,
		},
	],
};

beforeEach(() => {
	vi.mocked(api.get).mockImplementation(async (url: string) => {
		if (url === "/trusted-uploaders/templates") return { data: TRUST };
		if (url === "/trusted-uploaders/") return { data: [] };
		if (url === "/media-profiles/options")
			return { data: EMPTY_PROFILE_OPTIONS };
		throw new Error(`unexpected request ${url}`);
	});
});

describe("Trust labels from the API", () => {
	test("the badge names a trusted indexer with the API label", async () => {
		renderWithClient(
			<TrustBadge
				trustCategory="indexer_trusted"
				safetyTemplate="balanced"
			/>,
		);
		expect(
			await screen.findByText(
				"Balanced-From-Api (Indexer-Label-From-Api)",
			),
		).toBeTruthy();
	});

	test("an unverified upload uses the API label", async () => {
		renderWithClient(<TrustBadge safetyTemplate="trusted" />);
		expect(
			await screen.findByText("Trusted-From-Api (Unverified-From-Api)"),
		).toBeTruthy();
	});

	test("the template cards and site tiers come from the API", async () => {
		renderWithClient(
			<SafetyTemplateTab
				formData={{
					...createDefaultFormData("en"),
					safety_template: "balanced",
				}}
				setFormData={vi.fn()}
			/>,
		);
		expect(
			await screen.findByText("Balanced-Description-From-Api"),
		).toBeTruthy();
		expect(screen.getByText("Site-From-Api")).toBeTruthy();
		expect(screen.getAllByText("Balanced-From-Api").length).toBe(2);
	});
});

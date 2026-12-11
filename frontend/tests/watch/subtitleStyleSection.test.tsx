import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import ProfileEditor from "@/components/watch/ProfileEditor";
import { normalizeProfile } from "@/lib/api/watch";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});

const patch = vi.mocked(api.patch);
const post = vi.mocked(api.post);

const stored = {
	id: 1,
	name: "Sam",
	avatar: "star",
	color: "#3b82f6",
	hasPin: false,
	isKids: false,
	autoplayNext: true,
	startInWatchMode: false,
	active: true,
	subtitle_style: {
		size: "large",
		color: "#00ffff",
		background: "box",
		position: "raised",
	},
};

beforeEach(() => {
	patch.mockReset();
	post.mockReset();
});

describe("profile subtitle style", () => {
	test("reads the stored style and saves changes with the profile", async () => {
		patch.mockResolvedValue({ data: stored });
		const onDone = vi.fn();
		renderWithClient(
			<ProfileEditor
				profile={normalizeProfile(stored)}
				canDelete={false}
				onDone={onDone}
			/>,
		);
		const section = screen.getByRole("region", { name: "Subtitle style" });
		expect(
			within(section).getByRole("button", { name: "Subtitle size" })
				.textContent,
		).toContain("Large");
		expect(
			within(section)
				.getByRole("radio", { name: "Cyan" })
				.getAttribute("aria-checked"),
		).toBe("true");

		fireEvent.click(within(section).getByRole("radio", { name: "Yellow" }));
		fireEvent.click(
			within(section).getByRole("button", {
				name: "Subtitle background",
			}),
		);
		fireEvent.click(await screen.findByRole("option", { name: "Outline" }));
		fireEvent.click(screen.getByRole("button", { name: "Save" }));

		await waitFor(() =>
			expect(patch).toHaveBeenCalledWith(
				"/profiles/1",
				expect.objectContaining({
					subtitleStyle: {
						size: "large",
						color: "#ffff00",
						background: "shadow",
						position: "raised",
					},
				}),
			),
		);
		await waitFor(() => expect(onDone).toHaveBeenCalled());
	});

	test("new profiles with the default style save in one request", async () => {
		post.mockResolvedValue({
			data: { ...stored, id: 9, subtitle_style: undefined },
		});
		const onDone = vi.fn();
		renderWithClient(
			<ProfileEditor
				profile={null}
				defaultName="Kit"
				canDelete={false}
				onDone={onDone}
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Create profile" }));
		await waitFor(() => expect(onDone).toHaveBeenCalled());
		expect(post).toHaveBeenCalledWith(
			"/profiles",
			expect.not.objectContaining({ subtitleStyle: expect.anything() }),
		);
		expect(patch).not.toHaveBeenCalled();
	});

	test("a new profile keeps a style picked before it was created", async () => {
		post.mockResolvedValue({
			data: { ...stored, id: 9, subtitle_style: undefined },
		});
		patch.mockResolvedValue({ data: { ...stored, id: 9 } });
		const onDone = vi.fn();
		renderWithClient(
			<ProfileEditor
				profile={null}
				defaultName="Kit"
				canDelete={false}
				onDone={onDone}
			/>,
		);
		const section = screen.getByRole("region", { name: "Subtitle style" });
		fireEvent.click(within(section).getByRole("radio", { name: "Yellow" }));
		fireEvent.click(screen.getByRole("button", { name: "Create profile" }));
		await waitFor(() => expect(onDone).toHaveBeenCalled());
		expect(patch).toHaveBeenCalledWith("/profiles/9", {
			subtitleStyle: {
				size: "medium",
				color: "#ffff00",
				background: "shadow",
				position: "bottom",
			},
		});
	});
});

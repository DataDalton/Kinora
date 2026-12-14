import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import {
	AudioPage,
	ChaptersPage,
	EqualizerPage,
	PicturePage,
} from "@/components/player/PlayerSettingsPages";
import SeekBar from "@/components/player/SeekBar";
import {
	BUILT_IN_EQ_PRESETS,
	DEFAULT_AUDIO_SETTINGS,
	DEFAULT_PICTURE_SETTINGS,
	type AudioSettings,
	type EqPreset,
} from "@/lib/api/playerSettings";

function renderAudio(
	audio: AudioSettings = DEFAULT_AUDIO_SETTINGS,
	extra: Partial<Parameters<typeof AudioPage>[0]> = {},
) {
	const props = {
		audio,
		onChange: vi.fn(),
		onReset: vi.fn(),
		onBack: vi.fn(),
		onEqualizer: vi.fn(),
		eqPresets: [] as EqPreset[],
		loudnessKnown: true,
		error: null,
		remembered: false,
		onRemember: vi.fn(),
		titleWord: "show",
		...extra,
	};
	render(
		<div role="menu">
			<AudioPage {...props} />
		</div>,
	);
	return props;
}

describe("audio page", () => {
	test("segmented choices change one option", () => {
		const props = renderAudio();
		const dialog = screen.getByRole("group", { name: "Clear dialog" });
		fireEvent.click(
			within(dialog).getByRole("menuitemradio", { name: "High" }),
		);
		expect(props.onChange).toHaveBeenCalledWith({
			...DEFAULT_AUDIO_SETTINGS,
			dialog: "high",
		});
		const downmix = screen.getByRole("group", { name: "Downmix" });
		const automatic = within(downmix).getByRole("menuitemradio", {
			name: "Automatic",
		});
		expect(automatic.getAttribute("aria-checked")).toBe("true");
		fireEvent.click(
			within(downmix).getByRole("menuitemradio", { name: "Mono" }),
		);
		expect(props.onChange).toHaveBeenLastCalledWith(
			expect.objectContaining({ downmix: "mono" }),
		);
	});

	test("leveling, sliders and the equalizer entry", () => {
		const props = renderAudio();
		fireEvent.click(
			screen.getByRole("menuitemcheckbox", { name: /Volume leveling/ }),
		);
		expect(props.onChange).toHaveBeenCalledWith(
			expect.objectContaining({ leveling: true }),
		);
		fireEvent.change(screen.getByRole("slider", { name: "Volume boost" }), {
			target: { value: "150" },
		});
		expect(props.onChange).toHaveBeenLastCalledWith(
			expect.objectContaining({ boost: 150 }),
		);
		fireEvent.change(screen.getByRole("slider", { name: "Balance" }), {
			target: { value: "-40" },
		});
		expect(props.onChange).toHaveBeenLastCalledWith(
			expect.objectContaining({ balance: -40 }),
		);
		fireEvent.click(screen.getByRole("menuitem", { name: /Equalizer/ }));
		expect(props.onEqualizer).toHaveBeenCalled();
	});

	test("the delay runs from zero to two seconds and names the TV for earlier sound", () => {
		renderAudio();
		const delay = screen.getByRole("slider", { name: "Audio delay" });
		expect(delay.getAttribute("min")).toBe("0");
		expect(delay.getAttribute("max")).toBe("2000");
		expect(screen.getByText(/set in the TV app/)).toBeTruthy();
	});

	test("a negative delay from the TV shows as in step with a note", () => {
		renderAudio({ ...DEFAULT_AUDIO_SETTINGS, delayMs: -200 });
		const delay = screen.getByRole("slider", {
			name: "Audio delay",
		}) as HTMLInputElement;
		expect(delay.value).toBe("0");
		expect(screen.getByText(/Set to -0.2 s in the TV app/)).toBeTruthy();
	});

	test("leveling explains when the loudness is not measured", () => {
		renderAudio(DEFAULT_AUDIO_SETTINGS, { loudnessKnown: false });
		expect(
			screen.getByText("Starts once this title's loudness is measured"),
		).toBeTruthy();
	});

	test("remember switch, reset and back", () => {
		const props = renderAudio({
			...DEFAULT_AUDIO_SETTINGS,
			night: "light",
		});
		fireEvent.click(
			screen.getByRole("menuitemcheckbox", {
				name: /Remember for this show/,
			}),
		);
		expect(props.onRemember).toHaveBeenCalledWith(true);
		fireEvent.click(screen.getByRole("menuitem", { name: "Reset audio" }));
		expect(props.onReset).toHaveBeenCalled();
		fireEvent.click(screen.getByRole("menuitem", { name: "Audio" }));
		expect(props.onBack).toHaveBeenCalled();
	});

	test("reset is off at the defaults and the switch hides where a title cannot remember", () => {
		renderAudio(DEFAULT_AUDIO_SETTINGS, { onRemember: null });
		expect(
			(
				screen.getByRole("menuitem", {
					name: "Reset audio",
				}) as HTMLButtonElement
			).disabled,
		).toBe(true);
		expect(
			screen.queryByRole("menuitemcheckbox", { name: /Remember/ }),
		).toBeNull();
	});

	test("a save error shows on the page", () => {
		renderAudio(DEFAULT_AUDIO_SETTINGS, { error: "Not saved" });
		expect(screen.getByRole("alert").textContent).toContain("Not saved");
	});
});

describe("equalizer page", () => {
	function renderEq(
		audio: AudioSettings = DEFAULT_AUDIO_SETTINGS,
		eqPresets: EqPreset[] = [],
	) {
		const props = {
			audio,
			onChange: vi.fn(),
			onBack: vi.fn(),
			eqPresets,
			onSavePresets: vi.fn(),
			error: null,
		};
		render(
			<div role="menu">
				<EqualizerPage {...props} />
			</div>,
		);
		return props;
	}

	test("a band change marks the bands as custom", () => {
		const props = renderEq();
		const sliders = screen.getAllByRole("slider");
		expect(sliders).toHaveLength(10);
		fireEvent.change(screen.getByRole("slider", { name: "1 kHz" }), {
			target: { value: "3" },
		});
		const next = props.onChange.mock.calls[0][0] as AudioSettings;
		expect(next.eq.preset).toBe("custom");
		expect(next.eq.bands[5]).toBe(3);
	});

	test("saving a preset adds it and selects it", () => {
		const audio = {
			...DEFAULT_AUDIO_SETTINGS,
			eq: { preset: "custom", bands: [2, 0, 0, 0, 0, 0, 0, 0, 0, 0] },
		};
		const props = renderEq(audio);
		const save = screen.getByRole("menuitem", { name: "Save preset" });
		expect((save as HTMLButtonElement).disabled).toBe(true);
		fireEvent.change(screen.getByRole("textbox", { name: "Preset name" }), {
			target: { value: " Kitchen " },
		});
		fireEvent.click(save);
		const presets = props.onSavePresets.mock.calls[0][0] as EqPreset[];
		expect(presets).toHaveLength(1);
		expect(presets[0].name).toBe("Kitchen");
		expect(presets[0].bands).toEqual(audio.eq.bands);
		expect(props.onChange).toHaveBeenCalledWith(
			expect.objectContaining({
				eq: {
					preset: `custom:${presets[0].id}`,
					bands: audio.eq.bands,
				},
			}),
		);
	});

	test("a saved preset can be deleted, and Flat resets the bands", () => {
		const bands = [1, 1, 1, 1, 1, 1, 1, 1, 1, 1];
		const presets = [{ id: "p1", name: "Warm", bands }];
		const props = renderEq(
			{ ...DEFAULT_AUDIO_SETTINGS, eq: { preset: "custom:p1", bands } },
			presets,
		);
		fireEvent.click(screen.getByRole("menuitem", { name: "Delete Warm" }));
		expect(props.onSavePresets).toHaveBeenCalledWith([]);
		fireEvent.click(screen.getByRole("menuitem", { name: "Flat" }));
		expect(props.onChange).toHaveBeenLastCalledWith(
			expect.objectContaining({
				eq: { preset: "flat", bands: BUILT_IN_EQ_PRESETS[0].bands },
			}),
		);
	});
});

describe("picture page", () => {
	test("sliders, aspect and reset", () => {
		const onChange = vi.fn();
		const onReset = vi.fn();
		render(
			<div role="menu">
				<PicturePage
					picture={{ ...DEFAULT_PICTURE_SETTINGS, contrast: 10 }}
					onChange={onChange}
					onReset={onReset}
					onBack={vi.fn()}
					error={null}
					remembered
					onRemember={vi.fn()}
					titleWord="movie"
				/>
			</div>,
		);
		fireEvent.change(screen.getByRole("slider", { name: "Brightness" }), {
			target: { value: "-20" },
		});
		expect(onChange).toHaveBeenCalledWith(
			expect.objectContaining({ brightness: -20, contrast: 10 }),
		);
		const aspect = screen.getByRole("group", { name: "Aspect and zoom" });
		expect(within(aspect).getAllByRole("menuitemradio")).toHaveLength(7);
		fireEvent.click(
			within(aspect).getByRole("menuitemradio", { name: "Zoom" }),
		);
		expect(onChange).toHaveBeenLastCalledWith(
			expect.objectContaining({ aspect: "zoom" }),
		);
		const remember = screen.getByRole("menuitemcheckbox", {
			name: /Remember for this movie/,
		});
		expect(remember.getAttribute("aria-checked")).toBe("true");
		fireEvent.click(
			screen.getByRole("menuitem", { name: "Reset picture" }),
		);
		expect(onReset).toHaveBeenCalled();
	});
});

describe("chapters page", () => {
	test("lists the chapters, marks the playing one and seeks", () => {
		const onSeek = vi.fn();
		render(
			<div role="menu">
				<ChaptersPage
					chapters={[
						{ start: 0, end: 120, title: "Opening" },
						{ start: 120, end: 600, title: "" },
					]}
					position={200}
					onSeek={onSeek}
					onBack={vi.fn()}
				/>
			</div>,
		);
		const rows = screen.getAllByRole("menuitemradio");
		expect(rows).toHaveLength(2);
		expect(rows[0].getAttribute("aria-checked")).toBe("false");
		expect(rows[1].getAttribute("aria-checked")).toBe("true");
		expect(rows[1].textContent).toContain("Chapter 2");
		fireEvent.click(rows[1]);
		expect(onSeek).toHaveBeenCalledWith(120);
	});
});

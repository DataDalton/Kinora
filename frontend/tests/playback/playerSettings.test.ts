import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import {
	BUILT_IN_EQ_PRESETS,
	DEFAULT_AUDIO_SETTINGS,
	DEFAULT_PICTURE_SETTINGS,
	DEFAULT_PLAYER_SETTINGS,
	isAudioAtDefaults,
	levelingGainDb,
	mergePlayerSettings,
	normalizeEqPresets,
	normalizePlayerSettings,
	presetBands,
	presetIdForBands,
	UNSAVED_PRESET,
} from "@/lib/api/playerSettings";
import type { PlaybackSession } from "@/lib/api/playback";
import {
	SETTINGS_SAVE_DELAY_MS,
	usePlayerSettings,
} from "@/components/player/usePlayerSettings";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});

const get = vi.mocked(api.get);
const put = vi.mocked(api.put);
const patch = vi.mocked(api.patch);

describe("player settings normalizing", () => {
	test("missing and unknown values fall back to the defaults", () => {
		expect(normalizePlayerSettings(null)).toEqual(DEFAULT_PLAYER_SETTINGS);
		const settings = normalizePlayerSettings({
			audio: {
				dialog: "loud",
				boost: 500,
				balance: -300,
				delayMs: -9000,
				eq: { preset: "voice", bands: [30, -30] },
			},
			picture: { brightness: 12, aspect: "circle" },
			music: { repeat: "one", crossfadeSeconds: 99 },
		});
		expect(settings.audio.dialog).toBe("off");
		expect(settings.audio.boost).toBe(200);
		expect(settings.audio.balance).toBe(-100);
		expect(settings.audio.delayMs).toBe(-2000);
		expect(settings.audio.eq.bands).toHaveLength(10);
		expect(settings.audio.eq.bands[0]).toBe(12);
		expect(settings.audio.eq.bands[1]).toBe(-12);
		expect(settings.picture).toEqual({
			...DEFAULT_PICTURE_SETTINGS,
			brightness: 12,
		});
		expect(settings.music.repeat).toBe("one");
		expect(settings.music.crossfadeSeconds).toBe(12);
	});

	test("a title override lays over the profile and leaves music alone", () => {
		const base = normalizePlayerSettings({
			audio: { night: "light", boost: 150 },
			music: { shuffle: true },
		});
		const merged = mergePlayerSettings(base, {
			audio: { boost: 120 },
			picture: { contrast: 10 },
		});
		expect(merged.audio.night).toBe("light");
		expect(merged.audio.boost).toBe(120);
		expect(merged.picture.contrast).toBe(10);
		expect(merged.music.shuffle).toBe(true);
		expect(mergePlayerSettings(base, null)).toBe(base);
	});

	test("saved presets drop entries without an id or a name", () => {
		const presets = normalizeEqPresets([
			{ id: "a", name: "Mine", bands: [1, 2] },
			{ id: "", name: "Nameless id" },
			{ id: "b", name: "  " },
		]);
		expect(presets).toHaveLength(1);
		expect(presets[0].bands).toHaveLength(10);
	});

	test("bands map back to the preset they came from", () => {
		const voice = BUILT_IN_EQ_PRESETS.find(
			(preset) => preset.id === "voice",
		)!;
		const mine = [{ id: "m1", name: "Mine", bands: [...voice.bands] }];
		expect(presetIdForBands(voice.bands, [])).toBe("voice");
		// The saved preset keeps its name while it is the current choice.
		expect(presetIdForBands(voice.bands, mine, "custom:m1")).toBe(
			"custom:m1",
		);
		const odd = [5, 0, 0, 0, 0, 0, 0, 0, 0, 0];
		expect(presetIdForBands(odd, [])).toBe(UNSAVED_PRESET);
		expect(presetBands("custom:m1", mine)).toEqual(voice.bands);
		expect(presetBands("missing", mine)).toBeNull();
	});

	test("leveling aims at the target loudness within the limit", () => {
		expect(levelingGainDb(null)).toBe(0);
		expect(
			levelingGainDb({ integrated: -26, truePeak: null, range: null }),
		).toBe(6);
		expect(
			levelingGainDb({ integrated: -2, truePeak: null, range: null }),
		).toBe(-12);
		expect(isAudioAtDefaults(DEFAULT_AUDIO_SETTINGS)).toBe(true);
		expect(
			isAudioAtDefaults({ ...DEFAULT_AUDIO_SETTINGS, leveling: true }),
		).toBe(false);
	});
});

function sessionOf(change: Record<string, unknown> = {}): PlaybackSession {
	return {
		playSessionId: "s1",
		media: { mediaType: "episode", mediaId: 12 },
		playerSettings: { audio: { night: "light" } },
		playerSettingsRemembered: false,
		eqPresets: [],
		...change,
	} as unknown as PlaybackSession;
}

describe("usePlayerSettings", () => {
	beforeEach(() => {
		vi.useFakeTimers();
		get.mockReset();
		put.mockReset();
		patch.mockReset();
		get.mockResolvedValue({ data: { id: 7, name: "Sam" } });
		put.mockResolvedValue({ data: {} });
		patch.mockResolvedValue({ data: {} });
	});
	afterEach(() => {
		vi.useRealTimers();
	});

	test("starts from the session's settings", () => {
		const { result } = renderHook(() => usePlayerSettings(sessionOf()));
		expect(result.current.settings.audio.night).toBe("light");
		expect(result.current.canRemember).toBe(true);
		expect(result.current.remembered).toBe(false);
	});

	test("a change saves once to the profile after the rest", async () => {
		const { result } = renderHook(() => usePlayerSettings(sessionOf()));
		act(() =>
			result.current.changeAudio({
				...result.current.settings.audio,
				boost: 130,
			}),
		);
		act(() =>
			result.current.changeAudio({
				...result.current.settings.audio,
				boost: 140,
			}),
		);
		expect(result.current.settings.audio.boost).toBe(140);
		expect(patch).not.toHaveBeenCalled();
		await act(async () => {
			await vi.advanceTimersByTimeAsync(SETTINGS_SAVE_DELAY_MS);
		});
		expect(patch).toHaveBeenCalledTimes(1);
		const [url, body] = patch.mock.calls[0];
		expect(url).toBe("/profiles/7");
		expect(body).toEqual({
			playerSettings: {
				audio: expect.objectContaining({ boost: 140, night: "light" }),
			},
		});
		expect(put).not.toHaveBeenCalled();
	});

	test("while remembered, changes save to the title", async () => {
		const { result } = renderHook(() =>
			usePlayerSettings(sessionOf({ playerSettingsRemembered: true })),
		);
		act(() =>
			result.current.changePicture({
				...DEFAULT_PICTURE_SETTINGS,
				saturation: 20,
			}),
		);
		await act(async () => {
			await vi.advanceTimersByTimeAsync(SETTINGS_SAVE_DELAY_MS);
		});
		expect(patch).not.toHaveBeenCalled();
		expect(put).toHaveBeenCalledWith(
			"/playback/show-preferences/episode/12",
			{
				playerSettings: {
					audio: expect.objectContaining({ night: "light" }),
					picture: expect.objectContaining({ saturation: 20 }),
				},
			},
		);
	});

	test("turning remember on saves the title, and off forgets it for the profile's", async () => {
		get.mockResolvedValue({
			data: {
				id: 7,
				name: "Sam",
				playerSettings: { audio: { dialog: "high" } },
			},
		});
		const { result } = renderHook(() => usePlayerSettings(sessionOf()));
		await act(async () => {
			result.current.setRemembered(true);
			await vi.runAllTimersAsync();
		});
		expect(result.current.remembered).toBe(true);
		expect(put).toHaveBeenLastCalledWith(
			"/playback/show-preferences/episode/12",
			{
				playerSettings: expect.objectContaining({
					audio: expect.anything(),
				}),
			},
		);
		await act(async () => {
			result.current.setRemembered(false);
			await vi.runAllTimersAsync();
		});
		expect(put).toHaveBeenLastCalledWith(
			"/playback/show-preferences/episode/12",
			{ playerSettings: null },
		);
		expect(result.current.remembered).toBe(false);
		expect(result.current.settings.audio.dialog).toBe("high");
	});

	test("reset puts a block back to its defaults", async () => {
		const { result } = renderHook(() => usePlayerSettings(sessionOf()));
		act(() => result.current.reset("audio"));
		expect(result.current.settings.audio).toEqual(DEFAULT_AUDIO_SETTINGS);
		await act(async () => {
			await vi.advanceTimersByTimeAsync(SETTINGS_SAVE_DELAY_MS);
		});
		expect(patch).toHaveBeenCalledWith("/profiles/7", {
			playerSettings: { audio: DEFAULT_AUDIO_SETTINGS },
		});
	});

	test("tracks and extras cannot keep their own settings", () => {
		const { result } = renderHook(() =>
			usePlayerSettings(
				sessionOf({ media: { mediaType: "extra", mediaId: 3 } }),
			),
		);
		expect(result.current.canRemember).toBe(false);
		act(() => result.current.setRemembered(true));
		expect(result.current.remembered).toBe(false);
		expect(put).not.toHaveBeenCalled();
	});

	test("a failed save shows an error", async () => {
		patch.mockRejectedValue(new Error("offline"));
		const { result } = renderHook(() => usePlayerSettings(sessionOf()));
		act(() =>
			result.current.changeAudio({
				...result.current.settings.audio,
				balance: 20,
			}),
		);
		await act(async () => {
			await vi.advanceTimersByTimeAsync(SETTINGS_SAVE_DELAY_MS);
		});
		expect(result.current.error).toBeTruthy();
	});

	test("saved presets go to the profile", async () => {
		const { result } = renderHook(() => usePlayerSettings(sessionOf()));
		const presets = [{ id: "a", name: "Mine", bands: Array(10).fill(1) }];
		await act(async () => {
			result.current.saveEqPresets(presets);
			await vi.runAllTimersAsync();
		});
		expect(result.current.eqPresets).toEqual(presets);
		expect(patch).toHaveBeenCalledWith("/profiles/7", {
			eqPresets: presets,
		});
	});

	test("a preset saved and chosen in the same event keeps both changes", async () => {
		const { result } = renderHook(() => usePlayerSettings(sessionOf()));
		const presets = [{ id: "a", name: "Mine", bands: Array(10).fill(1) }];
		await act(async () => {
			result.current.saveEqPresets(presets);
			result.current.changeAudio({
				...result.current.settings.audio,
				eq: { preset: "custom:a", bands: presets[0].bands },
			});
			await vi.runAllTimersAsync();
		});
		expect(result.current.eqPresets).toEqual(presets);
		expect(result.current.settings.audio.eq.preset).toBe("custom:a");
	});

	test("an audio and a picture change in the same event both apply and save", async () => {
		const { result } = renderHook(() => usePlayerSettings(sessionOf()));
		await act(async () => {
			result.current.changeAudio({
				...result.current.settings.audio,
				boost: 150,
			});
			result.current.changePicture({
				...result.current.settings.picture,
				brightness: 10,
			});
			await vi.advanceTimersByTimeAsync(SETTINGS_SAVE_DELAY_MS + 10);
		});
		expect(result.current.settings.audio.boost).toBe(150);
		expect(result.current.settings.picture.brightness).toBe(10);
		const saved = patch.mock.calls[patch.mock.calls.length - 1][1] as {
			playerSettings: {
				audio: { boost: number };
				picture: { brightness: number };
			};
		};
		expect(saved.playerSettings.audio.boost).toBe(150);
		expect(saved.playerSettings.picture.brightness).toBe(10);
	});
});

"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import {
	Captions,
	ChevronDown,
	ChevronsRight,
	Music2,
	Play,
	RotateCcw,
	RotateCw,
	SkipForward,
	Square,
	Volume2,
	VolumeX,
	X,
} from "lucide-react";
import PlayPauseIcon from "@/components/player/PlayPauseIcon";
import SeekBar from "@/components/player/SeekBar";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { SKIP_LABELS } from "@/lib/playback/markers";
import { formatTimecode } from "@/lib/playback/time";
import { describeRemoteError } from "@/lib/remote/api";
import {
	estimatedPosition,
	type RemoteController,
} from "@/lib/remote/controllers";
import type { RemoteCommand } from "@/lib/remote/types";
import { KindIcon } from "./KindIcon";

const SKIP_SECONDS = 10;
// The position shown between state reports moves on this often.
const TICK_MS = 500;
const SUBTITLES_OFF = -1;
// A dragged volume slider sends its value once it rests this long.
const VOLUME_SEND_DELAY_MS = 250;

const BUTTON_CLASS =
	"p-2 rounded-full text-white hover:bg-white/20 transition cursor-pointer disabled:opacity-50";
const FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

// Full screen remote for another device or a Chromecast: play, pause, seek, skip, volume,
// audio and subtitle tracks, the next episode and stop.
export default function RemoteControlView({
	controller,
	onClose,
}: {
	controller: RemoteController;
	onClose: () => void;
}) {
	const snapshot = useSyncExternalStore(
		controller.subscribe,
		controller.getSnapshot,
		controller.getSnapshot,
	);
	const [now, setNow] = useState(() => Date.now());
	const [error, setError] = useState<string | null>(null);
	const [scrubbing, setScrubbing] = useState(false);
	const [volumeDraft, setVolumeDraft] = useState<number | null>(null);
	useModalDismiss({ onClose });

	const state = snapshot.state;
	const active = state?.playing === true;
	const running = active && !state.paused;

	useEffect(() => {
		if (!running) return;
		const timer = window.setInterval(() => setNow(Date.now()), TICK_MS);
		return () => window.clearInterval(timer);
	}, [running]);

	useEffect(() => () => controller.dispose(), [controller]);

	const send = useCallback(
		(command: RemoteCommand) => {
			setError(null);
			controller.send(command).catch((failure: unknown) => {
				setError(
					failure instanceof Error && controller.kind === "chromecast"
						? failure.message
						: describeRemoteError(failure),
				);
			});
		},
		[controller],
	);

	useEffect(() => {
		if (volumeDraft === null) return;
		const timer = window.setTimeout(() => {
			send({ command: "volume", volume: volumeDraft });
			setVolumeDraft(null);
		}, VOLUME_SEND_DELAY_MS);
		return () => window.clearTimeout(timer);
	}, [volumeDraft, send]);

	const position = estimatedPosition(snapshot, now);
	const duration = state?.duration ?? 0;
	const audioOptions: SelectOption<number>[] = (state?.audioTracks ?? []).map(
		(track) => ({ value: track.index, label: track.label }),
	);
	const subtitleOptions: SelectOption<number>[] = [
		{ value: SUBTITLES_OFF, label: "Off" },
		...(state?.subtitleTracks ?? []).map((track) => ({
			value: track.index,
			label: track.label,
		})),
	];
	const muted = state?.muted === true || state?.volume === 0;

	return (
		<div
			role="dialog"
			aria-modal="true"
			aria-label={`Remote control for ${controller.name}`}
			className="fixed inset-0 z-[70] overflow-hidden text-white"
			style={{ backgroundColor: "#000" }}
			onKeyDown={(event) => {
				// Keys stay in the remote instead of reaching the player's shortcuts.
				if (event.key !== "Escape") event.stopPropagation();
			}}
		>
			{state?.imageUrl && (
				<div
					className="absolute inset-0"
					style={{
						backgroundImage: `url(${JSON.stringify(state.imageUrl)})`,
						backgroundSize: "cover",
						backgroundPosition: "center",
						opacity: 0.25,
					}}
				/>
			)}
			<div
				className="relative h-full w-full max-w-md mx-auto flex flex-col p-6 gap-6 overflow-y-auto"
				style={{ paddingBottom: 32 }}
			>
				<div className="flex items-center gap-3">
					<button
						type="button"
						onClick={onClose}
						className={BUTTON_CLASS}
						aria-label="Close remote"
						title="Close remote"
						autoFocus
					>
						<ChevronDown className="w-6 h-6" />
					</button>
					<div className="flex-1 min-w-0">
						<p className="text-xs uppercase tracking-wider text-white/70">
							{controller.kind === "chromecast"
								? "Casting to"
								: "Playing on"}
						</p>
						<p className="flex items-center gap-2 font-semibold truncate">
							<KindIcon
								kind={controller.kind}
								className="w-4 h-4"
							/>
							<span className="truncate">{controller.name}</span>
						</p>
					</div>
				</div>

				<div className="flex-1 flex flex-col justify-end gap-4">
					{snapshot.gone ? (
						<p className="text-sm text-white/80">
							{controller.name} is no longer available.
						</p>
					) : !active ? (
						<p className="text-sm text-white/80">
							Nothing is playing on {controller.name}.
						</p>
					) : (
						<>
							<div className="space-y-1">
								<h2 className="text-xl font-semibold truncate">
									{state.mediaType === "track" && (
										<Music2 className="w-5 h-5 inline mr-2" />
									)}
									{state.title}
								</h2>
								{state.subtitle && (
									<p className="text-sm text-white/80 truncate">
										{state.subtitle}
									</p>
								)}
							</div>

							<div>
								<SeekBar
									currentTime={position}
									duration={duration}
									bufferedEnd={position}
									onSeek={(seconds) =>
										send({
											command: "seek",
											position: seconds,
										})
									}
									onScrubChange={setScrubbing}
								/>
								<div className="flex justify-between text-sm font-mono text-white/80">
									<span>{formatTimecode(position)}</span>
									<span>{formatTimecode(duration)}</span>
								</div>
							</div>

							<div className="flex items-center justify-center gap-4">
								<button
									type="button"
									onClick={() =>
										send({
											command: "seek",
											position: Math.max(
												0,
												position - SKIP_SECONDS,
											),
										})
									}
									className={BUTTON_CLASS}
									aria-label="Back 10 seconds"
									disabled={scrubbing}
								>
									<RotateCcw className="w-6 h-6" />
								</button>
								<button
									type="button"
									onClick={() =>
										send({
											command: state.paused
												? "play"
												: "pause",
										})
									}
									className="w-20 h-20 rounded-full bg-white/10 hover:bg-white/20 transition flex items-center justify-center cursor-pointer"
									aria-label={state.paused ? "Play" : "Pause"}
								>
									<PlayPauseIcon
										playing={!state.paused}
										className="w-10 h-10"
									/>
								</button>
								<button
									type="button"
									onClick={() =>
										send({
											command: "seek",
											position:
												duration > 0
													? Math.min(
															duration,
															position +
																SKIP_SECONDS,
														)
													: position + SKIP_SECONDS,
										})
									}
									className={BUTTON_CLASS}
									aria-label="Forward 10 seconds"
									disabled={scrubbing}
								>
									<RotateCw className="w-6 h-6" />
								</button>
							</div>

							<div className="flex items-center gap-2">
								<button
									type="button"
									onClick={() =>
										send({
											command: "volume",
											muted: !muted,
										})
									}
									className={BUTTON_CLASS}
									aria-label={muted ? "Unmute" : "Mute"}
								>
									{muted ? (
										<VolumeX className="w-5 h-5" />
									) : (
										<Volume2 className="w-5 h-5" />
									)}
								</button>
								<input
									type="range"
									min="0"
									max="1"
									step="0.05"
									value={
										volumeDraft ??
										(muted ? 0 : state.volume)
									}
									onChange={(event) =>
										setVolumeDraft(
											parseFloat(event.target.value),
										)
									}
									aria-label="Volume"
									className="flex-1 h-1.5 bg-white/10 rounded-full appearance-none cursor-pointer [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:w-3 [&::-webkit-slider-thumb]:h-3 [&::-webkit-slider-thumb]:bg-primary [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:cursor-pointer [&::-moz-range-thumb]:w-3 [&::-moz-range-thumb]:h-3 [&::-moz-range-thumb]:bg-primary [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border-0 [&::-moz-range-thumb]:cursor-pointer"
								/>
							</div>

							{audioOptions.length > 1 && (
								<div className="space-y-2">
									<p className="flex items-center gap-2 text-xs font-medium text-white/70 uppercase tracking-wider">
										<Music2 className="w-3 h-3" />
										Audio
									</p>
									<SelectDropdown
										value={
											state.audioIndex ??
											audioOptions[0].value
										}
										options={audioOptions}
										onChange={(index) =>
											send({ command: "audio", index })
										}
										ariaLabel="Audio track"
										className={`${FIELD_CLASS} text-card-foreground`}
									/>
								</div>
							)}
							{state.subtitleTracks.length > 0 && (
								<div className="space-y-2">
									<p className="flex items-center gap-2 text-xs font-medium text-white/70 uppercase tracking-wider">
										<Captions className="w-3 h-3" />
										Subtitles
									</p>
									<SelectDropdown
										value={
											state.subtitleIndex ?? SUBTITLES_OFF
										}
										options={subtitleOptions}
										onChange={(index) =>
											send(
												index === SUBTITLES_OFF
													? { command: "subtitle" }
													: {
															command: "subtitle",
															index,
														},
											)
										}
										ariaLabel="Subtitles"
										className={`${FIELD_CLASS} text-card-foreground`}
									/>
								</div>
							)}

							{(state.skip || state.upNext) && (
								<div className="space-y-3">
									{state.skip && (
										<button
											type="button"
											onClick={() =>
												state.skip &&
												send({
													command: "seek",
													position: state.skip.end,
												})
											}
											className="watch-focus w-full flex items-center justify-center gap-2 px-4 py-3 rounded-lg bg-white/10 text-white border border-white/20 hover:bg-white/20 transition font-semibold cursor-pointer"
										>
											<ChevronsRight className="w-5 h-5" />
											{SKIP_LABELS[state.skip.kind]}
										</button>
									)}
									{state.upNext && (
										<div
											role="region"
											aria-label="Up next"
											className="flex items-center gap-3 p-3 rounded-xl bg-white/10 border border-white/20"
										>
											{state.upNext.imageUrl && (
												<div
													className="shrink-0 rounded-lg bg-black/70"
													style={{
														width: 96,
														aspectRatio: "16 / 9",
														backgroundImage: `url(${JSON.stringify(state.upNext.imageUrl)})`,
														backgroundSize: "cover",
														backgroundPosition:
															"center",
													}}
												/>
											)}
											<div className="flex-1 min-w-0">
												<p className="text-xs uppercase tracking-wider text-white/70">
													{state.upNext
														.secondsLeft !== null
														? `Up next in ${state.upNext.secondsLeft} ${state.upNext.secondsLeft === 1 ? "second" : "seconds"}`
														: "Up next"}
												</p>
												<p className="font-semibold truncate">
													{state.upNext.title}
												</p>
												<div className="flex items-center gap-2 mt-2">
													<button
														type="button"
														onClick={() =>
															send({
																command: "next",
															})
														}
														className="watch-focus flex items-center gap-1 px-3 py-1.5 rounded-lg bg-primary text-primary-foreground hover:opacity-90 transition text-sm font-medium cursor-pointer"
													>
														<Play className="w-4 h-4" />
														Play now
													</button>
													<button
														type="button"
														onClick={() =>
															send({
																command:
																	"cancelNext",
															})
														}
														className="watch-focus flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer"
													>
														<X className="w-4 h-4" />
														Cancel
													</button>
												</div>
											</div>
										</div>
									)}
								</div>
							)}

							<div className="flex items-center gap-2 flex-wrap">
								{state.next && (
									<button
										type="button"
										onClick={() =>
											send({ command: "next" })
										}
										className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer"
										title={state.next.title}
									>
										<SkipForward className="w-4 h-4" />
										{state.mediaType === "track"
											? "Next track"
											: "Next episode"}
									</button>
								)}
								<button
									type="button"
									onClick={() => send({ command: "stop" })}
									className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer"
								>
									<Square className="w-4 h-4" />
									{controller.kind === "chromecast"
										? "Stop casting"
										: "Stop"}
								</button>
							</div>
						</>
					)}
					{error && (
						<p role="alert" className="text-sm text-destructive">
							{error}
						</p>
					)}
				</div>
			</div>
		</div>
	);
}

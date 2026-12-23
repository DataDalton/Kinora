import {
	beaconProgress,
	beaconStop,
	reportProgress,
	stopPlaybackSession,
	streamTokenFromUrl,
	type ProgressReport,
} from "../api/playback";
import { onSessionStopped } from "./stopNotices";

// How often the position is sent while a session is open. Reports also keep the server's
// session record alive while playback is paused.
export const PROGRESS_INTERVAL_MS = 10_000;
// How often the interval reports while paused. The pause itself is reported at once, and the
// position does not move, so these reports only keep the session record alive.
export const PAUSED_REPORT_INTERVAL_MS = 60_000;

export const PLAYBACK_LIMIT_MESSAGE =
	"Playback stopped because this profile reached its watch time limit.";

// Where playback is. Until a stream has loaded its element says 0, so the position the session
// starts at stands in for it, or a stream that never loads would overwrite the saved one.
export function mediaPosition(
	media: HTMLMediaElement,
	startPosition = 0,
): number {
	if (!Number.isFinite(media.currentTime)) return startPosition;
	const loading =
		media.currentTime === 0 &&
		media.readyState < HTMLMediaElement.HAVE_CURRENT_DATA;
	return loading ? startPosition : media.currentTime;
}

export interface SessionReporterOptions {
	// Called once when the server ends the session because of the profile's watch limits,
	// after the media is paused, with the reason to show.
	onLimitReached?: (reason: string) => void;
	// Called once the session has ended and the server holds its last position, which can be
	// after the player is gone.
	onSaved?: () => void;
}

export interface SessionReporter {
	// Sends the current position now.
	report: (extra?: Partial<ProgressReport>) => void;
	// Detaches the listeners and ends the session on the server.
	stop: () => void;
}

// Reports a session's position every interval while playing, every PAUSED_REPORT_INTERVAL_MS
// while paused, and on pause, seek, end and when the page is hidden. Closing the page ends
// the session through a beacon that carries the stream token, since a request in flight
// during unload is cancelled. When a report answers with
// stop, or an administrator stops the session from the dashboard, the media is paused,
// reporting ends and options.onLimitReached gets the reason. Without that callback the
// reason is shown with window.alert.
export function startSessionReporting(
	media: HTMLMediaElement,
	session: {
		playSessionId: string;
		streamUrl: string;
		startPosition?: number;
	},
	options: SessionReporterOptions = {},
): SessionReporter {
	const { playSessionId } = session;
	const streamToken = streamTokenFromUrl(session.streamUrl);
	let stopped = false;
	let lastReportAt = 0;
	// The reports still on their way. A stop waits for them, since a stop that reached the
	// server first would end the session and the report behind it would find it gone.
	let inFlight: Promise<unknown> = Promise.resolve();

	const position = () => mediaPosition(media, session.startPosition);

	const report = (extra: Partial<ProgressReport> = {}) => {
		if (stopped) return;
		lastReportAt = Date.now();
		const sent = reportProgress(playSessionId, {
			position: position(),
			paused: media.paused,
			...extra,
		})
			.then((answer) => {
				if (answer?.stop)
					onLimit(answer.reason ?? PLAYBACK_LIMIT_MESSAGE);
			})
			.catch(() => {});
		inFlight = Promise.all([inFlight, sent]);
	};

	// The server already ended the session, so no stop call follows.
	const onLimit = (reason: string) => {
		if (stopped) return;
		stopped = true;
		media.pause();
		if (options.onLimitReached) options.onLimitReached(reason);
		else if (typeof window !== "undefined") window.alert(reason);
		void inFlight.then(() => options.onSaved?.());
	};

	const onPause = () => {
		if (!media.ended) report({ paused: true });
	};
	const onSeeked = () => report();
	const onEnded = () => report({ ended: true, paused: true });
	const onVisibility = () => {
		if (stopped) return;
		if (document.visibilityState === "hidden" && streamToken) {
			beaconProgress(playSessionId, streamToken, {
				position: position(),
				paused: media.paused,
			});
		} else {
			report();
		}
	};
	const onPageHide = () => {
		if (stopped) return;
		stopped = true;
		if (streamToken) beaconStop(playSessionId, streamToken, position());
		else stopPlaybackSession(playSessionId, position()).catch(() => {});
	};

	const stopListener = onSessionStopped(playSessionId, (reason) =>
		onLimit(reason),
	);
	media.addEventListener("pause", onPause);
	media.addEventListener("seeked", onSeeked);
	media.addEventListener("ended", onEnded);
	document.addEventListener("visibilitychange", onVisibility);
	window.addEventListener("pagehide", onPageHide);
	const timer = window.setInterval(() => {
		if (
			media.paused &&
			Date.now() - lastReportAt < PAUSED_REPORT_INTERVAL_MS
		)
			return;
		report();
	}, PROGRESS_INTERVAL_MS);

	return {
		report,
		stop: () => {
			window.clearInterval(timer);
			stopListener();
			media.removeEventListener("pause", onPause);
			media.removeEventListener("seeked", onSeeked);
			media.removeEventListener("ended", onEnded);
			document.removeEventListener("visibilitychange", onVisibility);
			window.removeEventListener("pagehide", onPageHide);
			if (stopped) return;
			stopped = true;
			const finalPosition = position();
			inFlight.then(() =>
				stopPlaybackSession(playSessionId, finalPosition)
					.catch(() => {})
					.then(() => options.onSaved?.()),
			);
		},
	};
}

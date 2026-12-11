"use client";

import { useEffect, useRef, useState } from "react";
import axios from "axios";
import { KeyRound, Loader2, RefreshCw, Smartphone } from "lucide-react";
import {
	formatUserCode,
	pollDeviceLink,
	startDeviceLink,
	type DeviceLinkStart,
} from "@/lib/api/deviceLinks";
import { apiErrorMessage } from "@/lib/apiError";

// Seconds added to the poll interval each time the server answers slow_down.
const SLOW_DOWN_STEP_SECONDS = 5;
// Seconds before a failed poll is tried again when the server sent no Retry-After.
const RETRY_SECONDS = 10;

interface PhoneSignInProps {
	onSignedIn: (accessToken: string, refreshToken: string) => void;
	onCancel: () => void;
}

type LinkState =
	| { phase: "starting" }
	| { phase: "waiting"; link: DeviceLinkStart; expiresAt: number }
	| { phase: "denied" }
	| { phase: "failed"; message: string };

function retryAfterSeconds(error: unknown): number {
	if (axios.isAxiosError(error)) {
		const seconds = Number(error.response?.headers?.["retry-after"]);
		if (Number.isFinite(seconds) && seconds > 0) return seconds;
	}
	return RETRY_SECONDS;
}

function clockText(seconds: number): string {
	const minutes = Math.floor(seconds / 60);
	return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

// Shows a QR code and a short code that a signed-in phone approves on the /link page, then
// signs this device in. A new code replaces the old one when it expires.
export default function PhoneSignIn({
	onSignedIn,
	onCancel,
}: PhoneSignInProps) {
	const [state, setState] = useState<LinkState>({ phase: "starting" });
	// Bumped to throw away the current code and start a new one.
	const [generation, setGeneration] = useState(0);
	const [now, setNow] = useState(() => Date.now());
	const onSignedInRef = useRef(onSignedIn);
	useEffect(() => {
		onSignedInRef.current = onSignedIn;
	});

	useEffect(() => {
		let cancelled = false;
		let timer: ReturnType<typeof setTimeout> | undefined;

		const schedule = (seconds: number, run: () => void) => {
			timer = setTimeout(run, seconds * 1000);
		};

		const pollLoop = (link: DeviceLinkStart, intervalSeconds: number) => {
			schedule(intervalSeconds, async () => {
				if (cancelled) return;
				try {
					const result = await pollDeviceLink(link.deviceCode);
					if (cancelled) return;
					if (
						result.status === "approved" &&
						result.accessToken &&
						result.refreshToken
					) {
						onSignedInRef.current(
							result.accessToken,
							result.refreshToken,
						);
						return;
					}
					if (result.status === "denied") {
						setState({ phase: "denied" });
						return;
					}
					if (result.status === "expired") {
						setState({ phase: "starting" });
						setGeneration((value) => value + 1);
						return;
					}
					const next =
						result.status === "slow_down"
							? intervalSeconds + SLOW_DOWN_STEP_SECONDS
							: Math.max(intervalSeconds, result.interval);
					pollLoop(link, next);
				} catch (error) {
					if (!cancelled)
						pollLoop(
							link,
							Math.max(intervalSeconds, retryAfterSeconds(error)),
						);
				}
			});
		};

		startDeviceLink()
			.then((link) => {
				if (cancelled) return;
				setState({
					phase: "waiting",
					link,
					expiresAt: Date.now() + link.expiresIn * 1000,
				});
				pollLoop(link, link.interval);
			})
			.catch((error) => {
				if (cancelled) return;
				setState({
					phase: "failed",
					message: apiErrorMessage(
						error,
						"A sign-in code could not be created.",
					),
				});
			});

		return () => {
			cancelled = true;
			if (timer) clearTimeout(timer);
		};
	}, [generation]);

	const waiting = state.phase === "waiting" ? state : null;

	// Ticks the countdown and starts a new code once the current one runs out.
	useEffect(() => {
		if (!waiting) return;
		const ticker = setInterval(() => {
			const current = Date.now();
			setNow(current);
			if (current >= waiting.expiresAt) {
				setState({ phase: "starting" });
				setGeneration((value) => value + 1);
			}
		}, 1000);
		return () => clearInterval(ticker);
	}, [waiting]);

	const restart = () => {
		setState({ phase: "starting" });
		setGeneration((value) => value + 1);
	};

	const secondsLeft = waiting
		? Math.max(0, Math.ceil((waiting.expiresAt - now) / 1000))
		: 0;

	return (
		<div className="space-y-6 text-center" data-testid="phone-sign-in">
			{state.phase === "starting" && (
				<div className="flex flex-col items-center py-12">
					<Loader2 className="w-10 h-10 animate-spin text-primary mb-4" />
					<p className="text-muted-foreground">
						Creating a sign-in code...
					</p>
				</div>
			)}

			{waiting && (
				<>
					<p className="text-muted-foreground">
						Scan the code with your phone, or open{" "}
						<span className="font-semibold text-foreground">
							{waiting.link.verificationUrl}
						</span>{" "}
						on a signed-in device and enter the code below.
					</p>
					{waiting.link.qrCode && (
						<div className="flex justify-center">
							{/* eslint-disable-next-line @next/next/no-img-element --
							     The API returns this as a data URI, which next/image cannot optimize. */}
							<img
								src={waiting.link.qrCode}
								alt="QR code that opens the sign-in approval page"
								className="rounded-2xl"
								style={{
									width: "min(320px, 70vw)",
									height: "min(320px, 70vw)",
									imageRendering: "pixelated",
									background: "#ffffff",
								}}
							/>
						</div>
					)}
					<div>
						<p
							className="font-bold text-foreground"
							style={{
								fontSize: "clamp(2rem, 6vw, 3.5rem)",
								letterSpacing: "0.15em",
								fontFamily: "ui-monospace, monospace",
							}}
							aria-label={`Sign-in code ${waiting.link.userCode.split("").join(" ")}`}
						>
							{formatUserCode(waiting.link.userCode)}
						</p>
						<p
							className="mt-2 text-sm text-muted-foreground"
							aria-live="polite"
						>
							Code expires in {clockText(secondsLeft)}
						</p>
					</div>
					<div className="flex items-center justify-center gap-2 text-sm text-muted-foreground">
						<Loader2 className="w-4 h-4 animate-spin" />
						Waiting for approval on your phone
					</div>
				</>
			)}

			{state.phase === "denied" && (
				<div className="rounded-lg bg-destructive/10 border border-destructive/50 p-4">
					<div className="text-sm text-destructive font-medium">
						The sign-in was denied on the phone.
					</div>
				</div>
			)}

			{state.phase === "failed" && (
				<div className="rounded-lg bg-destructive/10 border border-destructive/50 p-4">
					<div className="text-sm text-destructive font-medium">
						{state.message}
					</div>
				</div>
			)}

			{(state.phase === "denied" || state.phase === "failed") && (
				<button
					type="button"
					onClick={restart}
					autoFocus
					className="w-full flex items-center justify-center gap-2 py-3 px-4 rounded-lg bg-background border-2 border-input text-foreground font-medium text-base hover:bg-accent hover:border-primary focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 transition-all"
				>
					<RefreshCw className="w-5 h-5" />
					Get a new code
				</button>
			)}

			<button
				type="button"
				onClick={onCancel}
				className="w-full flex items-center justify-center gap-2 text-sm text-muted-foreground hover:text-foreground transition-colors"
			>
				<KeyRound className="w-4 h-4" />
				Sign in with a password
			</button>
			<p className="flex items-center justify-center gap-2 text-xs text-muted-foreground">
				<Smartphone className="w-4 h-4" />
				The phone must already be signed in to Kinora.
			</p>
		</div>
	);
}

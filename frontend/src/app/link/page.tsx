"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
	ArrowRight,
	CheckCircle2,
	Delete,
	Globe,
	Loader2,
	ShieldAlert,
	Tv,
	X,
	XCircle,
} from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import PinPad from "@/components/watch/PinPad";
import { useViewerProfiles } from "@/components/watch/useViewerProfiles";
import { useOptionalPermissions } from "@/contexts/PermissionContext";
import { useSpatialNavigation } from "@/hooks/useSpatialNavigation";
import { apiErrorMessage } from "@/lib/apiError";
import { relativeTime } from "@/lib/format";
import {
	approveDeviceLink,
	denyDeviceLink,
	formatUserCode,
	getDeviceLink,
	normalizeUserCode,
	USER_CODE_ALPHABET,
	USER_CODE_LENGTH,
	type DeviceLinkDecision,
} from "@/lib/api/deviceLinks";
import { getServerIdentity, SERVER_IDENTITY_QUERY_KEY } from "@/lib/api/server";

// Value of the profile choice that leaves the choice to the TV.
const ASK_ON_DEVICE = 0;

const keyClass =
	"flex items-center justify-center rounded-xl bg-muted text-foreground text-2xl font-semibold hover:bg-accent transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";
const keyStyle = { height: 64 };
const primaryButtonClass =
	"w-full flex items-center justify-center gap-2 py-3 px-4 rounded-lg bg-gradient-to-r from-[#27272a] to-[#3b82f6] text-primary-foreground font-semibold text-base hover:shadow-lg focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed transition-all cursor-pointer";
const secondaryButtonClass =
	"w-full flex items-center justify-center gap-2 py-3 px-4 rounded-lg bg-background border-2 border-input text-foreground font-medium text-base hover:bg-accent hover:border-primary focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed transition-all cursor-pointer";

// Whether the device types with an on-screen keyboard of its own, read from its primary pointer.
function useTouchKeyboard(): boolean {
	const [touch, setTouch] = useState(false);
	useEffect(() => {
		if (typeof window.matchMedia !== "function") return;
		const query = window.matchMedia("(pointer: coarse)");
		const update = () => setTouch(query.matches);
		update();
		query.addEventListener("change", update);
		return () => query.removeEventListener("change", update);
	}, []);
	return touch;
}

function isTextField(element: Element | null): boolean {
	return (
		element instanceof HTMLInputElement ||
		element instanceof HTMLTextAreaElement
	);
}

interface CodeEntryProps {
	code: string;
	onChange: (code: string) => void;
	onSubmit: () => void;
	error: string | null;
}

// The code field with a large keypad of the code characters, usable by touch, keyboard
// and the arrow keys of a remote.
function CodeEntry({ code, onChange, onSubmit, error }: CodeEntryProps) {
	const complete = code.length === USER_CODE_LENGTH;
	// A phone or tablet types the code with its own keyboard, so the keypad is left out there.
	// A TV browser driven by a remote has no keyboard and keeps it.
	const touchKeyboard = useTouchKeyboard();
	const codeRef = useRef(code);
	const changeRef = useRef(onChange);
	const submitRef = useRef(onSubmit);
	useEffect(() => {
		codeRef.current = code;
		changeRef.current = onChange;
		submitRef.current = onSubmit;
	});

	// Typing on a keyboard fills the code while focus is on the keypad. The text field
	// handles its own typing.
	useEffect(() => {
		const handleKeyDown = (event: KeyboardEvent) => {
			if (event.altKey || event.ctrlKey || event.metaKey) return;
			if (isTextField(document.activeElement)) return;
			const key = event.key.toUpperCase();
			if (key.length === 1 && USER_CODE_ALPHABET.includes(key)) {
				event.preventDefault();
				changeRef.current(normalizeUserCode(codeRef.current + key));
			} else if (event.key === "Backspace") {
				event.preventDefault();
				changeRef.current(codeRef.current.slice(0, -1));
			} else if (
				event.key === "Enter" &&
				!(document.activeElement instanceof HTMLButtonElement) &&
				codeRef.current.length === USER_CODE_LENGTH
			) {
				event.preventDefault();
				submitRef.current();
			}
		};
		document.addEventListener("keydown", handleKeyDown);
		return () => document.removeEventListener("keydown", handleKeyDown);
	}, []);

	return (
		<form
			className="space-y-6"
			onSubmit={(event) => {
				event.preventDefault();
				if (complete) onSubmit();
			}}
		>
			<div>
				<label
					htmlFor="link-code"
					className="block text-sm font-semibold text-foreground mb-2"
				>
					Code shown on the TV
				</label>
				<input
					id="link-code"
					type="text"
					autoComplete="off"
					autoCapitalize="characters"
					autoCorrect="off"
					enterKeyHint="go"
					autoFocus={touchKeyboard}
					spellCheck={false}
					value={formatUserCode(code)}
					onChange={(event) =>
						onChange(normalizeUserCode(event.target.value))
					}
					placeholder="XXXX-XXXX"
					className="w-full px-4 py-3 rounded-lg text-center bg-background border-2 border-input text-foreground placeholder:text-muted-foreground focus:outline-none focus:border-primary focus:ring-4 focus:ring-ring/20 transition-all duration-200"
					style={{
						fontSize: "clamp(1.75rem, 5vw, 2.5rem)",
						letterSpacing: "0.15em",
						fontFamily: "ui-monospace, monospace",
					}}
				/>
			</div>

			<p
				className="text-sm text-destructive text-center"
				style={{ minHeight: 20 }}
				role={error ? "alert" : undefined}
			>
				{error ?? ""}
			</p>

			{touchKeyboard && (
				<button
					type="submit"
					disabled={!complete}
					className={primaryButtonClass}
				>
					Continue
					<ArrowRight className="w-5 h-5" />
				</button>
			)}
			{!touchKeyboard && (
				<>
					<div
						className="grid gap-3"
						style={{
							gridTemplateColumns: "repeat(6, minmax(0, 1fr))",
						}}
					>
						{USER_CODE_ALPHABET.split("").map(
							(character, index) => (
								<button
									key={character}
									type="button"
									onClick={() =>
										onChange(
											normalizeUserCode(code + character),
										)
									}
									disabled={complete}
									data-spatial-default={
										index === 0 || undefined
									}
									className={keyClass}
									style={keyStyle}
								>
									{character}
								</button>
							),
						)}
					</div>
					<div className="grid grid-cols-3 gap-3">
						<button
							type="button"
							onClick={() => onChange("")}
							disabled={code.length === 0}
							className={keyClass}
							style={keyStyle}
							aria-label="Clear the code"
						>
							<X className="w-6 h-6" />
						</button>
						<button
							type="button"
							onClick={() => onChange(code.slice(0, -1))}
							disabled={code.length === 0}
							className={keyClass}
							style={keyStyle}
							aria-label="Delete last character"
						>
							<Delete className="w-6 h-6" />
						</button>
						<button
							type="submit"
							disabled={!complete}
							className="flex items-center justify-center rounded-xl bg-primary text-primary-foreground hover:opacity-90 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
							style={keyStyle}
							aria-label="Continue"
						>
							<ArrowRight className="w-6 h-6" />
						</button>
					</div>
				</>
			)}
		</form>
	);
}

// The server the TV signs in to, and whether it can reach it away from home. The TV reads the
// same identity once it is signed in and keeps every address in it.
function ServerNote() {
	const identity = useQuery({
		queryKey: SERVER_IDENTITY_QUERY_KEY,
		queryFn: getServerIdentity,
		retry: false,
	});
	const permissions = useOptionalPermissions();
	if (!identity.data) return null;
	const { name, publicAddress } = identity.data;
	return (
		<div className="flex items-start gap-3 rounded-lg border border-border p-4 text-left">
			<Globe className="w-5 h-5 text-muted-foreground shrink-0 mt-0.5" />
			<div className="text-sm text-muted-foreground space-y-1">
				<p className="font-medium text-foreground">
					Signs in to {name}
				</p>
				{publicAddress ? (
					<p>
						At home the TV uses this server on the local network.
						Away from home it also uses {publicAddress}.
					</p>
				) : (
					<p>
						The TV reaches this server on the home network only.
						{permissions?.hasPermission("system.admin") && (
							<>
								{" "}
								<Link
									href="/settings?section=network"
									className="text-primary hover:underline"
								>
									Set a public address
								</Link>{" "}
								to watch away from home.
							</>
						)}
					</p>
				)}
			</div>
		</div>
	);
}

interface ApprovalProps {
	userCode: string;
	onDecided: (
		decision: DeviceLinkDecision,
		profileName: string | null,
	) => void;
	onBack: (error: string | null) => void;
}

// What is asking to sign in, the profile it will watch as, and approve and deny.
function Approval({ userCode, onDecided, onBack }: ApprovalProps) {
	const link = useQuery({
		queryKey: ["device-link", userCode],
		queryFn: () => getDeviceLink(userCode),
		retry: false,
	});
	const profilesQuery = useViewerProfiles();
	const profiles = profilesQuery.data ?? [];
	const [chosen, setChosen] = useState<number | null>(null);
	const [pinOpen, setPinOpen] = useState(false);
	const [error, setError] = useState<string | null>(null);

	const profileId =
		chosen ?? (profiles.length === 1 ? profiles[0].id : ASK_ON_DEVICE);
	const profile = profiles.find((entry) => entry.id === profileId) ?? null;

	const approve = useMutation({
		mutationFn: (pin?: string) =>
			approveDeviceLink(
				userCode,
				profileId === ASK_ON_DEVICE ? null : profileId,
				pin,
			),
		onSuccess: (decision) => {
			setPinOpen(false);
			onDecided(decision, profile?.name ?? null);
		},
		onError: (failure) =>
			setError(
				apiErrorMessage(failure, "The device could not be signed in."),
			),
	});
	const deny = useMutation({
		mutationFn: () => denyDeviceLink(userCode),
		onSuccess: (decision) => onDecided(decision, null),
		onError: (failure) =>
			setError(
				apiErrorMessage(failure, "The sign-in could not be denied."),
			),
	});
	const busy = approve.isPending || deny.isPending;

	const { isError: linkFailed, error: linkError } = link;
	useEffect(() => {
		if (linkFailed) {
			onBack(
				apiErrorMessage(
					linkError,
					"That code is not valid. Check the code on the TV and try again.",
				),
			);
		}
	}, [linkFailed, linkError, onBack]);

	if (link.isPending || link.isError) {
		return (
			<div className="flex justify-center py-12">
				<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
			</div>
		);
	}

	const info = link.data;
	const options: SelectOption<number>[] = [
		{
			value: ASK_ON_DEVICE,
			label: "Ask on the TV",
			description: "The TV shows who is watching",
		},
		...profiles.map((entry) => ({
			value: entry.id,
			label: entry.name,
			description:
				[
					entry.isKids ? "Kids" : null,
					entry.hasPin ? "PIN protected" : null,
				]
					.filter(Boolean)
					.join(", ") || undefined,
		})),
	];

	const startApprove = () => {
		setError(null);
		if (profile?.hasPin) {
			setPinOpen(true);
		} else {
			approve.mutate(undefined);
		}
	};

	return (
		<div className="space-y-6">
			<div className="flex items-center gap-4 rounded-lg border border-border p-4">
				<div className="w-10 h-10 rounded-lg bg-muted flex items-center justify-center shrink-0">
					<Tv className="w-5 h-5 text-muted-foreground" />
				</div>
				<div className="flex-1 min-w-0 text-left">
					<p className="font-medium truncate">{info.deviceName}</p>
					<p className="text-sm text-muted-foreground truncate">
						{info.browser} on {info.os}
						{info.ipAddress ? ` · ${info.ipAddress}` : ""}
					</p>
					<p className="text-xs text-muted-foreground">
						Asked {relativeTime(info.createdAt)} with code{" "}
						{formatUserCode(info.userCode)}
					</p>
				</div>
			</div>

			<ServerNote />

			{info.approvalBlockedReason ? (
				<div className="flex items-start gap-3 rounded-lg bg-destructive/10 border border-destructive/50 p-4">
					<ShieldAlert className="w-5 h-5 text-destructive shrink-0" />
					<p className="text-sm text-destructive font-medium text-left">
						{info.approvalBlockedReason}
					</p>
				</div>
			) : (
				<div>
					<label
						htmlFor="link-profile"
						className="block text-sm font-semibold text-foreground mb-2"
					>
						Watch on the TV as
					</label>
					<SelectDropdown
						id="link-profile"
						value={profileId}
						options={options}
						onChange={setChosen}
						disabled={busy}
						ariaLabel="Profile for the TV"
					/>
				</div>
			)}

			{error && !pinOpen && (
				<p
					className="text-sm text-destructive text-center"
					role="alert"
				>
					{error}
				</p>
			)}

			<div className="space-y-3">
				{!info.approvalBlockedReason && (
					<button
						type="button"
						onClick={startApprove}
						disabled={busy}
						autoFocus
						className={primaryButtonClass}
					>
						{approve.isPending ? (
							<Loader2 className="w-5 h-5 animate-spin" />
						) : (
							<CheckCircle2 className="w-5 h-5" />
						)}
						Sign in the TV
					</button>
				)}
				<button
					type="button"
					onClick={() => {
						setError(null);
						deny.mutate();
					}}
					disabled={busy}
					className={secondaryButtonClass}
				>
					{deny.isPending ? (
						<Loader2 className="w-5 h-5 animate-spin" />
					) : (
						<XCircle className="w-5 h-5" />
					)}
					Deny
				</button>
				<button
					type="button"
					onClick={() => onBack(null)}
					disabled={busy}
					className="w-full text-sm text-muted-foreground hover:text-foreground transition-colors"
				>
					Enter another code
				</button>
			</div>

			{pinOpen && profile && (
				<PinPad
					title={`PIN for ${profile.name}`}
					subtitle="Enter the profile PIN to let the TV watch as it."
					error={error}
					busy={approve.isPending}
					onSubmit={(pin) => {
						setError(null);
						approve.mutate(pin);
					}}
					onCancel={() => {
						setPinOpen(false);
						setError(null);
					}}
				/>
			)}
		</div>
	);
}

type Outcome = { decision: DeviceLinkDecision; profileName: string | null };

// Signs in a TV or another device that shows a code, from a device that is already signed in.
// The QR code on the TV opens this page with ?code= filled in.
export default function LinkPage() {
	const searchParams = useSearchParams();
	const initialCode = normalizeUserCode(searchParams.get("code") ?? "");
	const [code, setCode] = useState(initialCode);
	const [submitted, setSubmitted] = useState<string | null>(
		initialCode.length === USER_CODE_LENGTH ? initialCode : null,
	);
	const [entryError, setEntryError] = useState<string | null>(null);
	const [outcome, setOutcome] = useState<Outcome | null>(null);
	const containerRef = useSpatialNavigation();

	const reset = () => {
		setOutcome(null);
		setSubmitted(null);
		setCode("");
		setEntryError(null);
	};

	const backToEntry = useCallback((error: string | null) => {
		setSubmitted(null);
		setEntryError(error);
	}, []);

	let content;
	if (outcome) {
		const approved = outcome.decision.status === "approved";
		content = (
			<div className="space-y-6 text-center">
				<div className="flex justify-center">
					{approved ? (
						<CheckCircle2 className="w-16 h-16 text-primary" />
					) : (
						<XCircle className="w-16 h-16 text-destructive" />
					)}
				</div>
				<div>
					<p className="text-xl font-bold">
						{approved
							? `${outcome.decision.deviceName} is signed in`
							: `${outcome.decision.deviceName} was not signed in`}
					</p>
					<p className="mt-2 text-sm text-muted-foreground">
						{approved
							? outcome.profileName
								? `It watches as ${outcome.profileName}. You can sign it out under Signed-in devices on your profile page.`
								: "It asks who is watching. You can sign it out under Signed-in devices on your profile page."
							: "The TV shows that the sign-in was denied."}
					</p>
				</div>
				<button
					type="button"
					onClick={reset}
					autoFocus
					className={secondaryButtonClass}
				>
					<Tv className="w-5 h-5" />
					Sign in another device
				</button>
			</div>
		);
	} else if (submitted) {
		content = (
			<Approval
				userCode={submitted}
				onDecided={(decision, profileName) =>
					setOutcome({ decision, profileName })
				}
				onBack={backToEntry}
			/>
		);
	} else {
		content = (
			<CodeEntry
				code={code}
				onChange={(next) => {
					setEntryError(null);
					setCode(next);
					// The last character sends the code. A full code that was
					// refused stays in the field and is not sent again by itself.
					if (
						next.length === USER_CODE_LENGTH &&
						code.length < USER_CODE_LENGTH
					) {
						setSubmitted(next);
					}
				}}
				onSubmit={() => setSubmitted(code)}
				error={entryError}
			/>
		);
	}

	return (
		<div
			ref={containerRef}
			className="w-full flex flex-col items-center px-4 py-12"
		>
			<div className="w-full" style={{ maxWidth: 520 }}>
				<div className="text-center mb-8">
					<div className="inline-flex items-center justify-center w-20 h-20 rounded-2xl bg-gradient-to-br from-[#27272a] to-[#3b82f6] mb-6 shadow-2xl">
						<Tv className="w-10 h-10 text-white" />
					</div>
					<h1 className="text-3xl font-bold mb-2">Sign in a TV</h1>
					<p className="text-muted-foreground">
						Enter the code the TV shows, or scan its QR code with
						this phone.
					</p>
				</div>
				<div className="bg-card border border-border rounded-2xl shadow-2xl p-8">
					{content}
				</div>
			</div>
		</div>
	);
}

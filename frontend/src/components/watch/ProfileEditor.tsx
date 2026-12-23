"use client";

import { useState, type ReactNode } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import ISO6391 from "iso-639-1";
import { Check, Loader2, Trash2 } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import ConfirmModal from "@/components/ConfirmModal";
import { apiErrorMessage } from "@/lib/apiError";
import {
	ACTIVE_PROFILE_QUERY_KEY,
	createProfile,
	deleteProfile,
	PROFILES_QUERY_KEY,
	updateProfile,
	type ProfileInput,
	type ViewerProfile,
} from "@/lib/api/watch";
import ProfileAvatar, {
	PROFILE_AVATAR_NAMES,
	PROFILE_AVATARS,
	PROFILE_COLORS,
} from "./ProfileAvatar";
import { PIN_MAX_LENGTH, PIN_MIN_LENGTH } from "./pinLength";
import SubtitleStyleSection from "./SubtitleStyleSection";
import ReplayGainSetting from "@/components/music/ReplayGainSetting";
import PictureQualitySection, {
	DEFAULT_PICTURE_SETTINGS,
} from "./PictureQualitySection";
import { DEFAULT_SUBTITLE_STYLE } from "@/lib/api/subtitles";
import { DEFAULT_PLAYER_SETTINGS } from "@/lib/api/playerSettings";
import PlayerDefaultsSection from "./PlayerDefaultsSection";
import { DEFAULT_STILL_WATCHING_AFTER } from "@/lib/playback/markers";
import { formCardGridStyle } from "@/lib/pageLayout";

export const DEFAULT_KIDS_MAX_AGE = 12;

const MAX_AGE_OPTIONS: SelectOption<number>[] = [
	3, 6, 7, 9, 10, 12, 13, 14, 15, 16, 17,
].map((age) => ({ value: age, label: `Rated for age ${age} and under` }));

function minutesLabel(minutes: number): string {
	const hours = Math.floor(minutes / 60);
	const rest = minutes % 60;
	if (hours === 0) return `${rest} minutes`;
	const hourText = hours === 1 ? "1 hour" : `${hours} hours`;
	return rest ? `${hourText} ${rest} minutes` : hourText;
}

const DAILY_MINUTES_OPTIONS: SelectOption<number>[] = [
	{ value: 0, label: "No limit" },
	...[30, 45, 60, 90, 120, 180, 240].map((minutes) => ({
		value: minutes,
		label: `${minutesLabel(minutes)} a day`,
	})),
];

function halfHours(fromHour: number, toHour: number): string[] {
	const times: string[] = [];
	for (let hour = fromHour; hour <= toHour; hour++) {
		for (const minute of ["00", "30"]) {
			times.push(`${String(hour % 24).padStart(2, "0")}:${minute}`);
		}
	}
	return times;
}

// 19:30 shows as 7:30 PM.
export function clockLabel(time: string): string {
	const [hourText, minute] = time.split(":");
	const hour = Number(hourText);
	const suffix = hour >= 12 ? "PM" : "AM";
	const twelve = hour % 12 === 0 ? 12 : hour % 12;
	return `${twelve}:${minute} ${suffix}`;
}

const BEDTIME_START_OPTIONS: SelectOption<string>[] = [
	{ value: "", label: "No bedtime" },
	...halfHours(17, 23).map((time) => ({
		value: time,
		label: clockLabel(time),
	})),
];
const BEDTIME_END_OPTIONS: SelectOption<string>[] = halfHours(5, 10).map(
	(time) => ({ value: time, label: clockLabel(time) }),
);

const STILL_WATCHING_OPTIONS: SelectOption<number>[] = [
	{ value: 0, label: "Never" },
	...[1, 2, 3, 4, 5, 6, 8, 10].map((count) => ({
		value: count,
		label:
			count === 1
				? "After 1 episode in a row"
				: `After ${count} episodes in a row`,
	})),
];

const CINEMA_OPTIONS: SelectOption<number>[] = [
	{ value: 0, label: "Off" },
	{ value: 1, label: "1 trailer" },
	{ value: 2, label: "2 trailers" },
	{ value: 3, label: "3 trailers" },
];

const LANGUAGE_CHOICES = ISO6391.getAllCodes()
	.map((code) => ({ value: code, label: ISO6391.getName(code) }))
	.sort((first, second) => first.label.localeCompare(second.label));

const AUDIO_OPTIONS: SelectOption<string>[] = [
	{ value: "", label: "As the file sets it" },
	...LANGUAGE_CHOICES,
];
const SUBTITLE_OPTIONS: SelectOption<string>[] = [
	{ value: "", label: "Off" },
	...LANGUAGE_CHOICES,
];

const fieldClass =
	"w-full px-4 py-3 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-base";
const dropdownClass =
	"watch-focus w-full flex items-center justify-between gap-2 px-4 py-3 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-base text-left cursor-pointer disabled:opacity-50";

function Switch({
	checked,
	onChange,
	label,
}: {
	checked: boolean;
	onChange: (value: boolean) => void;
	label: string;
}) {
	return (
		<button
			type="button"
			role="switch"
			aria-checked={checked}
			aria-label={label}
			onClick={() => onChange(!checked)}
			className={`watch-focus relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors cursor-pointer ${
				checked ? "bg-primary" : "bg-muted"
			}`}
		>
			<span
				className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
					checked ? "translate-x-6" : "translate-x-1"
				}`}
			/>
		</button>
	);
}

function Field({
	label,
	hint,
	children,
}: {
	label: string;
	hint?: string;
	children: ReactNode;
}) {
	return (
		<div className="space-y-2">
			<p className="font-medium">{label}</p>
			{children}
			{hint && <p className="text-sm text-muted-foreground">{hint}</p>}
		</div>
	);
}

function SwitchRow({
	label,
	hint,
	checked,
	onChange,
}: {
	label: string;
	hint?: string;
	checked: boolean;
	onChange: (value: boolean) => void;
}) {
	return (
		<div className="flex items-center justify-between gap-4">
			<div className="min-w-0">
				<p className="font-medium">{label}</p>
				{hint && (
					<p className="text-sm text-muted-foreground">{hint}</p>
				)}
			</div>
			<Switch checked={checked} onChange={onChange} label={label} />
		</div>
	);
}

function digitsOnly(value: string): string {
	return value.replace(/\D/g, "").slice(0, PIN_MAX_LENGTH);
}

function validPin(pin: string): boolean {
	return pin.length >= PIN_MIN_LENGTH && pin.length <= PIN_MAX_LENGTH;
}

interface ProfileEditorProps {
	// The profile to edit, or null to create one.
	profile: ViewerProfile | null;
	defaultName?: string;
	canDelete: boolean;
	onDone: () => void;
}

type PinAction = "keep" | "set" | "remove";

export default function ProfileEditor({
	profile,
	defaultName = "",
	canDelete,
	onDone,
}: ProfileEditorProps) {
	const queryClient = useQueryClient();
	const [name, setName] = useState(profile?.name ?? defaultName);
	const [avatar, setAvatar] = useState(profile?.avatar ?? "smile");
	const [color, setColor] = useState(profile?.color ?? PROFILE_COLORS[0]);
	const [isKids, setIsKids] = useState(profile?.isKids ?? false);
	const [maxAge, setMaxAge] = useState(
		profile?.maxAge ?? DEFAULT_KIDS_MAX_AGE,
	);
	const [dailyMinutes, setDailyMinutes] = useState(
		profile?.dailyMinutes ?? 0,
	);
	const [bedtimeStart, setBedtimeStart] = useState(
		profile?.bedtimeStart ?? "",
	);
	const [bedtimeEnd, setBedtimeEnd] = useState(
		profile?.bedtimeEnd ?? "07:00",
	);
	const [autoplayNext, setAutoplayNext] = useState(
		profile?.autoplayNext ?? true,
	);
	const [autoSkipIntro, setAutoSkipIntro] = useState(
		profile?.autoSkipIntro ?? false,
	);
	const [autoSkipCredits, setAutoSkipCredits] = useState(
		profile?.autoSkipCredits ?? false,
	);
	const [stillWatchingAfter, setStillWatchingAfter] = useState(
		profile?.stillWatchingAfter ?? DEFAULT_STILL_WATCHING_AFTER,
	);
	const [startInWatchMode, setStartInWatchMode] = useState(
		profile?.startInWatchMode ?? false,
	);
	const [ambientMode, setAmbientMode] = useState(
		profile?.ambientMode ?? false,
	);
	const [spoilerFree, setSpoilerFree] = useState(
		profile?.spoilerFree ?? false,
	);
	const [cinemaTrailers, setCinemaTrailers] = useState(
		profile?.cinemaTrailers ?? 0,
	);
	const [audioLanguage, setAudioLanguage] = useState(
		profile?.audioLanguage ?? "",
	);
	const [subtitleLanguage, setSubtitleLanguage] = useState(
		profile?.subtitleLanguage ?? "",
	);
	const [subtitleStyle, setSubtitleStyle] = useState(
		profile?.subtitleStyle ?? DEFAULT_SUBTITLE_STYLE,
	);
	const [picture, setPicture] = useState({
		hdrMode: profile?.hdrMode ?? DEFAULT_PICTURE_SETTINGS.hdrMode,
		toneMapping:
			profile?.toneMapping ?? DEFAULT_PICTURE_SETTINGS.toneMapping,
		maxQuality: profile?.maxQuality ?? DEFAULT_PICTURE_SETTINGS.maxQuality,
		remoteMaxQuality:
			profile?.remoteMaxQuality ??
			DEFAULT_PICTURE_SETTINGS.remoteMaxQuality,
	});
	const [initialPlayerSettings] = useState(
		profile?.playerSettings ?? DEFAULT_PLAYER_SETTINGS,
	);
	const [playerSettings, setPlayerSettings] = useState(initialPlayerSettings);
	const [pinAction, setPinAction] = useState<PinAction>("keep");
	const [newPin, setNewPin] = useState("");
	const [proofKind, setProofKind] = useState<"pin" | "password">("pin");
	const [proof, setProof] = useState("");
	const [confirmDelete, setConfirmDelete] = useState(false);
	const [validation, setValidation] = useState<string | null>(null);

	const refresh = () => {
		queryClient.invalidateQueries({ queryKey: PROFILES_QUERY_KEY });
		queryClient.invalidateQueries({ queryKey: ACTIVE_PROFILE_QUERY_KEY });
	};

	const save = useMutation({
		meta: { inlineError: true },
		mutationFn: (input: ProfileInput) =>
			profile ? updateProfile(profile.id, input) : createProfile(input),
		onSuccess: () => {
			refresh();
			onDone();
		},
	});
	const remove = useMutation({
		meta: { inlineError: true },
		mutationFn: () => deleteProfile(profile!.id),
		onSuccess: () => {
			refresh();
			onDone();
		},
	});

	const needsProof = !!profile?.hasPin && pinAction !== "keep";

	const submit = () => {
		setValidation(null);
		const trimmed = name.trim();
		if (!trimmed) {
			setValidation("Give the profile a name.");
			return;
		}
		if (pinAction === "set" && !validPin(newPin)) {
			setValidation(
				`The PIN needs ${PIN_MIN_LENGTH} to ${PIN_MAX_LENGTH} digits.`,
			);
			return;
		}
		if (needsProof && !proof) {
			setValidation(
				proofKind === "pin"
					? "Enter the current PIN to change it."
					: "Enter the account password to change the PIN.",
			);
			return;
		}
		const input: ProfileInput = {
			name: trimmed,
			avatar,
			color,
			isKids,
			maxAge: isKids ? maxAge : null,
			dailyMinutes: dailyMinutes > 0 ? dailyMinutes : null,
			bedtimeStart: bedtimeStart || null,
			bedtimeEnd: bedtimeStart ? bedtimeEnd : null,
			autoplayNext,
			autoSkipIntro,
			autoSkipCredits,
			stillWatchingAfter,
			startInWatchMode,
			ambientMode,
			spoilerFree,
			cinemaTrailers,
			audioLanguage: audioLanguage || null,
			subtitleLanguage: subtitleLanguage || null,
			subtitleStyle,
			...picture,
		};
		// Sent only when changed, so a player change made meanwhile is not overwritten.
		if (
			JSON.stringify(playerSettings) !==
			JSON.stringify(initialPlayerSettings)
		)
			input.playerSettings = playerSettings;
		if (pinAction === "set") input.pin = newPin;
		if (pinAction === "remove") input.pin = null;
		if (needsProof) {
			if (proofKind === "pin") input.currentPin = proof;
			else input.password = proof;
		}
		save.mutate(input);
	};

	const pinButton = (action: PinAction, label: string) => (
		<button
			type="button"
			onClick={() => {
				setPinAction(action);
				setNewPin("");
				setProof("");
			}}
			aria-pressed={pinAction === action}
			className={`watch-focus px-4 py-2 rounded-lg border-2 font-medium transition cursor-pointer ${
				pinAction === action
					? "border-primary bg-primary/20 text-foreground"
					: "border-border text-foreground/70 hover:bg-accent"
			}`}
		>
			{label}
		</button>
	);

	return (
		<form
			onSubmit={(event) => {
				event.preventDefault();
				submit();
			}}
			className="space-y-8"
		>
			<div className="flex items-center gap-4">
				<ProfileAvatar avatar={avatar} color={color} size={80} />
				<h2 className="text-2xl font-bold">
					{profile ? `Edit ${profile.name}` : "New profile"}
				</h2>
			</div>

			{/* Settings cards sit side by side once two fit at a readable width. */}
			<div
				className="grid gap-6"
				style={{ ...formCardGridStyle, alignItems: "start" }}
			>
				<div className="space-y-8">
					<Field label="Name">
						<input
							type="text"
							value={name}
							onChange={(event) => setName(event.target.value)}
							maxLength={50}
							className={`watch-focus ${fieldClass}`}
							aria-label="Name"
						/>
					</Field>

					<Field label="Avatar">
						<div
							className="flex flex-wrap gap-2"
							role="radiogroup"
							aria-label="Avatar"
						>
							{PROFILE_AVATAR_NAMES.map((key) => {
								const Icon = PROFILE_AVATARS[key];
								const selected = key === avatar;
								return (
									<button
										key={key}
										type="button"
										role="radio"
										aria-checked={selected}
										aria-label={key}
										onClick={() => setAvatar(key)}
										className={`watch-focus p-3 rounded-xl border-2 transition cursor-pointer ${
											selected
												? "border-primary bg-primary/20"
												: "border-border hover:bg-accent"
										}`}
									>
										<Icon className="w-6 h-6" />
									</button>
								);
							})}
						</div>
					</Field>

					<Field label="Color">
						<div
							className="flex flex-wrap gap-3"
							role="radiogroup"
							aria-label="Color"
						>
							{PROFILE_COLORS.map((swatch) => {
								const selected = swatch === color;
								return (
									<button
										key={swatch}
										type="button"
										role="radio"
										aria-checked={selected}
										aria-label={`Color ${swatch}`}
										onClick={() => setColor(swatch)}
										className="watch-focus flex items-center justify-center rounded-full cursor-pointer text-white"
										style={{
											width: 40,
											height: 40,
											backgroundColor: swatch,
											boxShadow: selected
												? "0 0 0 3px var(--color-background), 0 0 0 5px var(--color-foreground)"
												: undefined,
										}}
									>
										{selected && (
											<Check className="w-5 h-5" />
										)}
									</button>
								);
							})}
						</div>
					</Field>
				</div>

				<section className="space-y-5 p-5 rounded-xl border border-border bg-card">
					<SwitchRow
						label="Kids profile"
						hint="Shows only titles rated for the age below and keeps the profile inside Watch mode."
						checked={isKids}
						onChange={setIsKids}
					/>
					{isKids && (
						<Field label="Maximum age rating">
							<SelectDropdown
								value={maxAge}
								options={MAX_AGE_OPTIONS}
								onChange={setMaxAge}
								ariaLabel="Maximum age rating"
								className={dropdownClass}
							/>
						</Field>
					)}
					<Field label="Daily watch time">
						<SelectDropdown
							value={dailyMinutes}
							options={DAILY_MINUTES_OPTIONS}
							onChange={setDailyMinutes}
							ariaLabel="Daily watch time"
							className={dropdownClass}
						/>
					</Field>
					<div className="grid gap-4 sm:grid-cols-2">
						<Field label="Bedtime starts">
							<SelectDropdown
								value={bedtimeStart}
								options={BEDTIME_START_OPTIONS}
								onChange={setBedtimeStart}
								ariaLabel="Bedtime starts"
								className={dropdownClass}
							/>
						</Field>
						{bedtimeStart && (
							<Field label="Bedtime ends">
								<SelectDropdown
									value={bedtimeEnd}
									options={BEDTIME_END_OPTIONS}
									onChange={setBedtimeEnd}
									ariaLabel="Bedtime ends"
									className={dropdownClass}
								/>
							</Field>
						)}
					</div>
				</section>

				<section className="space-y-5 p-5 rounded-xl border border-border bg-card">
					<SwitchRow
						label="Play the next episode automatically"
						checked={autoplayNext}
						onChange={setAutoplayNext}
					/>
					<SwitchRow
						label="Skip intros automatically"
						hint="Jumps past detected intros and recaps without pressing Skip."
						checked={autoSkipIntro}
						onChange={setAutoSkipIntro}
					/>
					<SwitchRow
						label="Skip credits automatically"
						hint="Starts the next episode when the credits begin, or jumps past them when nothing follows."
						checked={autoSkipCredits}
						onChange={setAutoSkipCredits}
					/>
					<Field
						label="Ask if anyone is still watching"
						hint="Counts episodes that started on their own with no key press or tap in between."
					>
						<SelectDropdown
							value={stillWatchingAfter}
							options={STILL_WATCHING_OPTIONS}
							onChange={setStillWatchingAfter}
							ariaLabel="Ask if anyone is still watching"
							className={dropdownClass}
						/>
					</Field>
					<SwitchRow
						label="Start in Watch mode"
						hint="Opening Kinora goes straight to Watch mode."
						checked={startInWatchMode}
						onChange={setStartInWatchMode}
					/>
					<Field label="Preferred audio language">
						<SelectDropdown
							value={audioLanguage}
							options={AUDIO_OPTIONS}
							onChange={setAudioLanguage}
							ariaLabel="Preferred audio language"
							className={dropdownClass}
						/>
					</Field>
					<Field label="Preferred subtitle language">
						<SelectDropdown
							value={subtitleLanguage}
							options={SUBTITLE_OPTIONS}
							onChange={setSubtitleLanguage}
							ariaLabel="Preferred subtitle language"
							className={dropdownClass}
						/>
					</Field>
				</section>

				<section className="space-y-5 p-5 rounded-xl border border-border bg-card">
					<SwitchRow
						label="Ambient light"
						hint="Fills the space around the picture with soft colours taken from it."
						checked={ambientMode}
						onChange={setAmbientMode}
					/>
					<SwitchRow
						label="Hide spoilers"
						hint="Blurs the stills and hides the descriptions of episodes this profile has not watched, and the seek previews ahead of the playing moment."
						checked={spoilerFree}
						onChange={setSpoilerFree}
					/>
					<Field
						label="Trailers before a movie"
						hint="Trailers of library titles this profile has not watched, each one skippable."
					>
						<SelectDropdown
							value={cinemaTrailers}
							options={CINEMA_OPTIONS}
							onChange={setCinemaTrailers}
							ariaLabel="Trailers before a movie"
							className={dropdownClass}
						/>
					</Field>
				</section>

				<SubtitleStyleSection
					style={subtitleStyle}
					onChange={setSubtitleStyle}
					dropdownClass={dropdownClass}
				/>

				<PictureQualitySection
					settings={picture}
					onChange={setPicture}
					dropdownClass={dropdownClass}
				/>

				<PlayerDefaultsSection
					settings={playerSettings}
					onChange={setPlayerSettings}
					eqPresets={profile?.eqPresets ?? []}
					dropdownClass={dropdownClass}
				/>

				{/* The music setting belongs to the profile in use, so it shows only there. */}
				{profile?.active && (
					<ReplayGainSetting dropdownClass={dropdownClass} />
				)}

				<section className="space-y-4 p-5 rounded-xl border border-border bg-card">
					<div>
						<p className="font-medium">PIN</p>
						<p className="text-sm text-muted-foreground">
							{profile?.hasPin
								? "This profile asks for a PIN when someone opens it."
								: "Ask for a PIN when someone opens this profile."}
						</p>
					</div>
					<div className="flex flex-wrap gap-2">
						{pinButton(
							"keep",
							profile?.hasPin ? "Keep PIN" : "No PIN",
						)}
						{pinButton(
							"set",
							profile?.hasPin ? "Change PIN" : "Set a PIN",
						)}
						{profile?.hasPin && pinButton("remove", "Remove PIN")}
					</div>
					{pinAction === "set" && (
						<Field
							label="New PIN"
							hint={`${PIN_MIN_LENGTH} to ${PIN_MAX_LENGTH} digits.`}
						>
							<input
								type="password"
								inputMode="numeric"
								autoComplete="new-password"
								value={newPin}
								onChange={(event) =>
									setNewPin(digitsOnly(event.target.value))
								}
								className={`watch-focus ${fieldClass}`}
								aria-label="New PIN"
							/>
						</Field>
					)}
					{needsProof && (
						<div className="space-y-2">
							<div className="flex flex-wrap gap-2">
								<button
									type="button"
									onClick={() => {
										setProofKind("pin");
										setProof("");
									}}
									aria-pressed={proofKind === "pin"}
									className={`watch-focus px-3 py-1.5 rounded-lg text-sm font-medium transition cursor-pointer ${
										proofKind === "pin"
											? "bg-primary/20 text-foreground"
											: "text-muted-foreground hover:bg-accent"
									}`}
								>
									Use the current PIN
								</button>
								<button
									type="button"
									onClick={() => {
										setProofKind("password");
										setProof("");
									}}
									aria-pressed={proofKind === "password"}
									className={`watch-focus px-3 py-1.5 rounded-lg text-sm font-medium transition cursor-pointer ${
										proofKind === "password"
											? "bg-primary/20 text-foreground"
											: "text-muted-foreground hover:bg-accent"
									}`}
								>
									Use the account password
								</button>
							</div>
							<input
								type="password"
								inputMode={
									proofKind === "pin" ? "numeric" : undefined
								}
								autoComplete={
									proofKind === "pin"
										? "off"
										: "current-password"
								}
								value={proof}
								onChange={(event) =>
									setProof(
										proofKind === "pin"
											? digitsOnly(event.target.value)
											: event.target.value,
									)
								}
								className={`watch-focus ${fieldClass}`}
								aria-label={
									proofKind === "pin"
										? "Current PIN"
										: "Account password"
								}
							/>
						</div>
					)}
				</section>
			</div>

			{(validation || save.isError || remove.isError) && (
				<p className="text-destructive" role="alert">
					{validation ??
						apiErrorMessage(
							save.error ?? remove.error,
							"The profile could not be saved.",
						)}
				</p>
			)}

			<div className="flex flex-wrap items-center gap-3">
				<button
					type="submit"
					disabled={save.isPending}
					className="watch-focus inline-flex items-center gap-2 px-6 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition cursor-pointer disabled:opacity-50"
				>
					{save.isPending && (
						<Loader2 className="w-5 h-5 animate-spin" />
					)}
					{profile ? "Save" : "Create profile"}
				</button>
				<button
					type="button"
					onClick={onDone}
					className="watch-focus px-5 py-3 rounded-lg bg-muted font-semibold hover:bg-accent transition cursor-pointer"
				>
					Cancel
				</button>
				{profile && canDelete && (
					<button
						type="button"
						onClick={() => setConfirmDelete(true)}
						disabled={remove.isPending}
						className="watch-focus ml-auto inline-flex items-center gap-2 px-5 py-3 rounded-lg text-destructive hover:bg-destructive/10 font-semibold transition cursor-pointer disabled:opacity-50"
					>
						<Trash2 className="w-5 h-5" />
						Delete profile
					</button>
				)}
			</div>

			<ConfirmModal
				isOpen={confirmDelete}
				title={`Delete ${profile?.name ?? "profile"}?`}
				message="Its watch progress and settings are removed. The library stays as it is."
				confirmText="Delete"
				variant="danger"
				onConfirm={() => {
					setConfirmDelete(false);
					remove.mutate();
				}}
				onCancel={() => setConfirmDelete(false)}
			/>
		</form>
	);
}

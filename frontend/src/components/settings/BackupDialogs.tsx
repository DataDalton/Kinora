"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, Check, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import FilePicker from "@/components/FilePicker";

export const BACKUP_FILE_SUFFIX = ".kinora";
const MIN_PASSWORD_LENGTH = 8;
const PROGRESS_REFRESH_MS = 1000;
// The server goes down shortly after a restore finishes. Until then it still answers.
const RESTART_WAIT_MS = 8000;

const inputClass =
	"w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm";

type RestorePhase =
	| "saving"
	| "loading"
	| "updating"
	| "switching"
	| "done"
	| "failed";

const RESTORE_STEPS: { phase: RestorePhase; label: string }[] = [
	{ phase: "saving", label: "Backing up what is here now" },
	{ phase: "loading", label: "Reading the backup" },
	{ phase: "updating", label: "Updating it to this version" },
	{ phase: "switching", label: "Switching over" },
	{ phase: "done", label: "Restarting Kinora" },
];

function Dialog({
	title,
	onClose,
	busy,
	children,
}: {
	title: string;
	onClose: () => void;
	busy: boolean;
	children: ReactNode;
}) {
	const backdropProps = useModalDismiss({ onClose, disabled: busy });
	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdropProps}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label={title}
				className="bg-background rounded-lg max-w-md w-full border border-border shadow-2xl p-6"
			>
				<h2 className="text-xl font-bold mb-2">{title}</h2>
				{children}
			</div>
		</div>
	);
}

function DialogButtons({
	busy,
	disabled,
	confirmText,
	danger,
	onCancel,
}: {
	busy: boolean;
	disabled?: boolean;
	confirmText: string;
	danger?: boolean;
	onCancel: () => void;
}) {
	return (
		<div className="flex gap-3 justify-end pt-2">
			<button
				type="button"
				onClick={onCancel}
				disabled={busy}
				className="px-4 py-2 bg-muted text-foreground rounded-lg hover:opacity-90 transition text-sm cursor-pointer disabled:opacity-50"
			>
				Cancel
			</button>
			<button
				type="submit"
				disabled={busy || disabled}
				className={`flex items-center gap-2 px-4 py-2 rounded-lg hover:opacity-90 transition text-sm cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
					danger
						? "bg-destructive text-destructive-foreground"
						: "bg-primary text-primary-foreground"
				}`}
			>
				{busy && <Loader2 className="w-4 h-4 animate-spin" />}
				{confirmText}
			</button>
		</div>
	);
}

function saveBlob(data: Blob, filename: string) {
	const url = URL.createObjectURL(data);
	const link = document.createElement("a");
	link.href = url;
	link.download = filename;
	document.body.appendChild(link);
	link.click();
	link.remove();
	URL.revokeObjectURL(url);
}

function filenameOf(header: string | undefined): string {
	return (
		header?.match(/filename="?([^";]+)"?/)?.[1] ??
		`kinora-backup${BACKUP_FILE_SUFFIX}`
	);
}

// Asks for the password the downloaded file is locked with. name is a stored backup, or null
// for a new one of the current data.
export function BackupDownloadDialog({
	name,
	onClose,
}: {
	name: string | null;
	onClose: () => void;
}) {
	const [password, setPassword] = useState("");
	const [repeat, setRepeat] = useState("");
	const [error, setError] = useState<string | null>(null);

	const download = useMutation({
		mutationFn: async () => {
			const response = await api.post(
				"/admin/backups/download",
				{ password, name },
				{ responseType: "blob" },
			);
			saveBlob(
				response.data,
				filenameOf(response.headers["content-disposition"]),
			);
		},
		onSuccess: onClose,
		onError: (cause) =>
			setError(apiErrorMessage(cause, "The download failed")),
	});

	const submit = (event: FormEvent) => {
		event.preventDefault();
		if (password.length < MIN_PASSWORD_LENGTH) {
			setError(
				`Use a password of at least ${MIN_PASSWORD_LENGTH} characters`,
			);
			return;
		}
		if (password !== repeat) {
			setError("The two passwords differ");
			return;
		}
		setError(null);
		download.mutate();
	};

	return (
		<Dialog
			title="Download backup"
			onClose={onClose}
			busy={download.isPending}
		>
			<form onSubmit={submit} className="space-y-3">
				<p className="text-sm text-muted-foreground">
					One file with everything in it, including your saved
					passwords. Choose a password to lock it. You need it to
					restore the file, and Kinora can&apos;t recover it.
				</p>
				<input
					type="password"
					value={password}
					onChange={(event) => setPassword(event.target.value)}
					placeholder="Password"
					aria-label="Password"
					autoComplete="new-password"
					autoFocus
					className={inputClass}
				/>
				<input
					type="password"
					value={repeat}
					onChange={(event) => setRepeat(event.target.value)}
					placeholder="Repeat the password"
					aria-label="Repeat the password"
					autoComplete="new-password"
					className={inputClass}
				/>
				{error && (
					<p role="alert" className="text-sm text-destructive">
						{error}
					</p>
				)}
				<DialogButtons
					busy={download.isPending}
					confirmText={
						download.isPending ? "Preparing..." : "Download"
					}
					onCancel={onClose}
				/>
			</form>
		</Dialog>
	);
}

// Follows a restore by its id. Requests that fail while the server restarts are asked again.
function RestoreProgress({
	id,
	onFailed,
}: {
	id: string;
	onFailed: (message: string) => void;
}) {
	const [phase, setPhase] = useState<RestorePhase>("saving");

	useEffect(() => {
		let stopped = false;
		let timer: ReturnType<typeof setTimeout>;

		const waitForServer = async () => {
			try {
				await api.get("/auth/registration-status");
				if (!stopped) window.location.href = "/login";
			} catch {
				if (!stopped)
					timer = setTimeout(waitForServer, PROGRESS_REFRESH_MS);
			}
		};

		const check = async () => {
			try {
				const { data } = await api.get<{
					phase: RestorePhase;
					error: string | null;
				}>(`/admin/backups/restore/${id}`);
				if (stopped) return;
				if (data.phase === "failed") {
					onFailed(data.error ?? "The restore failed");
					return;
				}
				setPhase(data.phase);
				if (data.phase === "done") {
					timer = setTimeout(waitForServer, RESTART_WAIT_MS);
					return;
				}
			} catch {
				if (stopped) return;
			}
			timer = setTimeout(check, PROGRESS_REFRESH_MS);
		};

		timer = setTimeout(check, PROGRESS_REFRESH_MS);
		return () => {
			stopped = true;
			clearTimeout(timer);
		};
	}, [id, onFailed]);

	const current = RESTORE_STEPS.findIndex((step) => step.phase === phase);
	return (
		<div className="space-y-3">
			<ul className="space-y-2" aria-live="polite">
				{RESTORE_STEPS.map((step, index) => (
					<li
						key={step.phase}
						className={`flex items-center gap-2 text-sm ${
							index > current ? "text-muted-foreground" : ""
						}`}
					>
						{index < current ? (
							<Check className="w-4 h-4 text-primary shrink-0" />
						) : index === current ? (
							<Loader2 className="w-4 h-4 animate-spin text-primary shrink-0" />
						) : (
							<span className="w-4 h-4 shrink-0" />
						)}
						{step.label}
					</li>
				))}
			</ul>
			<p className="text-sm text-muted-foreground">
				Keep this page open. You&apos;ll be asked to sign in with an
				account from the backup.
			</p>
		</div>
	);
}

// Restores a downloaded file with its password, or a stored backup when one is given.
export function BackupRestoreDialog({
	stored,
	onClose,
}: {
	stored: { name: string; label: string } | null;
	onClose: () => void;
}) {
	const [file, setFile] = useState<File | null>(null);
	const [password, setPassword] = useState("");
	const [error, setError] = useState<string | null>(null);
	const [restoreId, setRestoreId] = useState<string | null>(null);
	const [fail] = useState(() => (message: string) => {
		setRestoreId(null);
		setError(message);
	});

	const start = useMutation({
		mutationFn: async () => {
			const form = new FormData();
			form.append("confirm", "true");
			if (stored) {
				form.append("name", stored.name);
			} else if (file) {
				form.append("file", file);
				form.append("password", password);
			}
			const response = await api.post<{ id: string }>(
				"/admin/backups/restore",
				form,
			);
			return response.data.id;
		},
		onSuccess: setRestoreId,
		onError: (cause) =>
			setError(apiErrorMessage(cause, "The restore could not start")),
	});

	const submit = (event: FormEvent) => {
		event.preventDefault();
		setError(null);
		start.mutate();
	};

	const running = start.isPending || restoreId !== null;
	return (
		<Dialog title="Restore backup" onClose={onClose} busy={running}>
			{restoreId ? (
				<RestoreProgress id={restoreId} onFailed={fail} />
			) : (
				<form onSubmit={submit} className="space-y-3">
					{stored ? (
						<p className="text-sm text-muted-foreground">
							Restore the backup from {stored.label}.
						</p>
					) : (
						<>
							<FilePicker
								accept={BACKUP_FILE_SUFFIX}
								file={file}
								placeholder="Choose your backup file"
								onFile={(chosen) => {
									setFile(chosen);
									setError(null);
								}}
							/>
							<input
								type="password"
								value={password}
								onChange={(event) =>
									setPassword(event.target.value)
								}
								placeholder="Password of the backup"
								aria-label="Password of the backup"
								autoComplete="off"
								className={inputClass}
							/>
						</>
					)}
					<p className="flex items-start gap-2 text-sm p-3 rounded-lg border border-destructive/40 bg-destructive/10">
						<AlertTriangle className="w-4 h-4 text-destructive shrink-0 mt-0.5" />
						This replaces everything in Kinora, including accounts
						and watch history. Your media files stay where they are,
						and what is here now is backed up first.
					</p>
					{error && (
						<p role="alert" className="text-sm text-destructive">
							{error}
						</p>
					)}
					<DialogButtons
						busy={running}
						disabled={!stored && (!file || !password)}
						confirmText="Restore"
						danger
						onCancel={onClose}
					/>
				</form>
			)}
		</Dialog>
	);
}

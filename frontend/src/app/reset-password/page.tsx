"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { CheckCircle2, Film, KeyRound, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { cn } from "@/lib/utils";
import HolographicGrid from "@/components/HolographicGrid";
import { useAccountRules } from "@/hooks/useAccountRules";

const inputClass = cn(
	"w-full px-4 py-3 rounded-lg",
	"bg-background border-2 border-input",
	"text-foreground placeholder:text-muted-foreground",
	"focus:outline-none focus:border-primary focus:ring-4 focus:ring-ring/20",
	"transition-all duration-200",
);

// Sets a new password through a one-time link an admin made for the account. Using the
// link signs the account out everywhere.
export default function ResetPasswordPage() {
	const accountRules = useAccountRules();
	const [token, setToken] = useState<string | null>(null);
	const [username, setUsername] = useState("");
	const [linkError, setLinkError] = useState("");
	const [checking, setChecking] = useState(true);
	const [password, setPassword] = useState("");
	const [confirmPassword, setConfirmPassword] = useState("");
	const [error, setError] = useState("");
	const [saving, setSaving] = useState(false);
	const [done, setDone] = useState(false);

	useEffect(() => {
		const linkToken = new URLSearchParams(window.location.search).get(
			"token",
		);
		if (!linkToken) {
			setLinkError("This reset link is incomplete. Ask for a new one.");
			setChecking(false);
			return;
		}
		api.get(`/auth/reset-password/${encodeURIComponent(linkToken)}`)
			.then((response) => {
				setToken(linkToken);
				setUsername(response.data?.username ?? "");
			})
			.catch((err) =>
				setLinkError(
					apiErrorMessage(
						err,
						"This reset link is not valid. Ask for a new one.",
					),
				),
			)
			.finally(() => setChecking(false));
	}, []);

	const handleSubmit = async (e: React.FormEvent) => {
		e.preventDefault();
		setError("");
		if (password !== confirmPassword) {
			setError("Passwords do not match");
			return;
		}
		if (accountRules && password.length < accountRules.passwordMinLength) {
			setError(
				`Password must be at least ${accountRules.passwordMinLength} characters long`,
			);
			return;
		}
		setSaving(true);
		try {
			await api.post("/auth/reset-password", { token, password });
			setDone(true);
		} catch (err) {
			setError(apiErrorMessage(err, "Could not change the password"));
		} finally {
			setSaving(false);
		}
	};

	return (
		<div className="min-h-screen relative flex items-center justify-center py-12 px-4 sm:px-6 lg:px-8 overflow-hidden bg-background">
			<HolographicGrid />

			<div className="relative w-full max-w-md z-10">
				<div className="text-center mb-8">
					<div className="inline-flex items-center justify-center w-20 h-20 rounded-2xl bg-gradient-to-br from-[#27272a] to-[#3b82f6] mb-6 shadow-lg">
						<Film className="w-10 h-10 text-white" />
					</div>
					<h1 className="text-6xl font-bold logo-gradient mb-3">
						Kinora
					</h1>
				</div>

				<div className="bg-card border border-border rounded-2xl shadow-2xl p-8 backdrop-blur-sm">
					{checking ? (
						<div className="flex justify-center py-6">
							<Loader2 className="w-8 h-8 animate-spin text-primary" />
						</div>
					) : linkError || done ? (
						<div className="space-y-6 text-center">
							{done ? (
								<div className="flex flex-col items-center gap-3">
									<CheckCircle2 className="w-10 h-10 text-green-500" />
									<p className="text-sm text-foreground">
										Password changed. Sign in with the new
										password.
									</p>
								</div>
							) : (
								<div className="rounded-lg bg-destructive/10 border border-destructive/50 p-4">
									<div className="text-sm text-destructive font-medium">
										{linkError}
									</div>
								</div>
							)}
							<Link
								href="/login"
								className="text-sm font-medium text-primary hover:underline"
							>
								Go to sign in
							</Link>
						</div>
					) : (
						<form className="space-y-6" onSubmit={handleSubmit}>
							<div className="text-center">
								<h2 className="text-2xl font-bold text-foreground">
									Set a New Password
								</h2>
								{username && (
									<p className="mt-2 text-sm text-muted-foreground">
										For {username}
									</p>
								)}
							</div>

							{error && (
								<div className="rounded-lg bg-destructive/10 border border-destructive/50 p-4">
									<div className="text-sm text-destructive font-medium">
										{error}
									</div>
								</div>
							)}

							<div className="space-y-4">
								<div>
									<label
										htmlFor="password"
										className="block text-sm font-semibold text-foreground mb-2"
									>
										New Password
									</label>
									<input
										id="password"
										type="password"
										autoComplete="new-password"
										required
										value={password}
										onChange={(e) =>
											setPassword(e.target.value)
										}
										className={inputClass}
										maxLength={
											accountRules?.passwordMaxLength
										}
										placeholder={
											accountRules
												? `At least ${accountRules.passwordMinLength} characters`
												: "Choose a password"
										}
									/>
								</div>
								<div>
									<label
										htmlFor="confirmPassword"
										className="block text-sm font-semibold text-foreground mb-2"
									>
										Confirm Password
									</label>
									<input
										id="confirmPassword"
										type="password"
										autoComplete="new-password"
										required
										value={confirmPassword}
										onChange={(e) =>
											setConfirmPassword(e.target.value)
										}
										className={inputClass}
										placeholder="Confirm the password"
									/>
								</div>
							</div>

							<button
								type="submit"
								disabled={saving}
								className={cn(
									"w-full flex items-center justify-center gap-2 py-3 px-4 rounded-lg",
									"bg-gradient-to-r from-[#27272a] to-[#3b82f6]",
									"text-primary-foreground font-semibold text-base",
									"hover:shadow-lg hover:scale-[1.02]",
									"focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2",
									"disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:scale-100",
									"transition-all cursor-pointer",
								)}
							>
								{saving ? (
									<Loader2 className="w-5 h-5 animate-spin" />
								) : (
									<KeyRound className="w-5 h-5" />
								)}
								Change Password
							</button>
						</form>
					)}
				</div>
			</div>
		</div>
	);
}

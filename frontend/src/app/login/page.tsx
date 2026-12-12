"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { LogIn, Loader2, Film, Globe, Smartphone } from "lucide-react";
import { api, storeTokens } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import {
	assertionToJson,
	toRequestOptions,
	type RequestOptionsJson,
} from "@/lib/webauthn";
import { cn } from "@/lib/utils";
import HolographicGrid from "@/components/HolographicGrid";
import PhoneSignIn from "./PhoneSignIn";
import {
	isCompleteTwoFactorCode,
	normalizeTwoFactorInput,
	type TwoFactorCodeLengths,
} from "@/lib/twoFactorCode";

interface OIDCProvider {
	id: number;
	name: string;
	enabled: boolean;
	button_text?: string;
}

// A path on this site to open after sign-in. Anything else, including addresses on other
// sites written as //host or with a scheme, falls back to the home page.
export function safeNextPath(value: string | null): string {
	if (!value || !value.startsWith("/") || value.startsWith("//")) return "/";
	if (value.includes("\\") || value.startsWith("/login")) return "/";
	return value;
}

// How long a complete authenticator code waits for more typing before it is sent.
const AUTHENTICATOR_SUBMIT_DELAY_MS = 500;

export default function LoginPage() {
	const router = useRouter();
	const searchParams = useSearchParams();
	// Read at render rather than in an effect. Seeding state from window inside
	// an effect caused a cascading render, and reading window during render
	// would not match the prerendered HTML.
	const registrationDisabled =
		searchParams.get("error") === "registration_disabled";
	// Where the visitor was going before the sign-in redirect, such as a /link page
	// opened from a TV's QR code.
	const afterSignIn = safeNextPath(searchParams.get("next"));

	const [username, setUsername] = useState("");
	const [password, setPassword] = useState("");
	const [error, setError] = useState(
		registrationDisabled
			? "New user registration is currently disabled. Please contact an administrator."
			: "",
	);
	const [loading, setLoading] = useState(false);
	const [errorTrigger, setErrorTrigger] = useState(
		registrationDisabled ? 1 : 0,
	);
	const [registrationEnabled, setRegistrationEnabled] = useState(true);
	const [oidcProviders, setOidcProviders] = useState<OIDCProvider[]>([]);
	const [checkingForwardAuth, setCheckingForwardAuth] = useState(true);
	// Shows the QR code a signed-in phone approves in place of the password form.
	// ?method=phone opens it directly, so a TV can be pointed straight at it.
	const [phoneSignIn, setPhoneSignIn] = useState(
		searchParams.get("method") === "phone",
	);

	const [requires2FA, setRequires2FA] = useState(false);
	const [totpEnabled, setTotpEnabled] = useState(false);
	const [webauthnEnabled, setWebauthnEnabled] = useState(false);
	// Token of the pending second step, sent back with the code or the security key answer.
	const [loginToken, setLoginToken] = useState("");
	const [webauthnOptions, setWebauthnOptions] =
		useState<RequestOptionsJson | null>(null);
	const [totpCode, setTotpCode] = useState("");
	const [codeLengths, setCodeLengths] = useState<TwoFactorCodeLengths>({
		totpCodeLength: 0,
		backupCodeLength: 0,
	});

	useEffect(() => {
		const checkForwardAuth = async () => {
			try {
				const response = await api.post("/auth/forward-auth");
				const { access_token, refresh_token } = response.data;

				storeTokens(access_token, refresh_token);

				window.dispatchEvent(new Event("auth:login"));
				router.push(afterSignIn);
				return true;
			} catch (error) {
				return false;
			}
		};

		const checkRegistrationStatus = async () => {
			try {
				const response = await api.get("/auth/registration-status");
				setRegistrationEnabled(response.data.enabled);
			} catch (error) {
				setRegistrationEnabled(true);
			}
		};

		const fetchOIDCProviders = async () => {
			try {
				const response = await api.get("/auth/oidc/providers");
				setOidcProviders(response.data);
			} catch (error) {
				console.error("Failed to fetch OIDC providers:", error);
			}
		};

		const initialize = async () => {
			const forwardAuthSuccess = await checkForwardAuth();
			if (!forwardAuthSuccess) {
				setCheckingForwardAuth(false);
				await Promise.all([
					checkRegistrationStatus(),
					fetchOIDCProviders(),
				]);
			}
		};

		initialize();
	}, [router, afterSignIn]);

	const handleSubmit = async (e: React.FormEvent) => {
		e.preventDefault();
		setLoading(true);
		setError("");

		try {
			const formData = new FormData();
			formData.append("username", username);
			formData.append("password", password);

			const response = await api.post("/auth/login", formData, {
				headers: {
					"Content-Type": "application/x-www-form-urlencoded",
				},
			});

			const data = response.data;

			if (data.requires_2fa) {
				setRequires2FA(true);
				setTotpEnabled(data.totp_enabled);
				setWebauthnEnabled(data.webauthn_enabled);
				setLoginToken(data.login_token);
				setWebauthnOptions(data.webauthn_options ?? null);
				setCodeLengths({
					totpCodeLength: data.totp_code_length,
					backupCodeLength: data.backup_code_length,
				});
				setLoading(false);
				return;
			}

			if (data.access_token && data.refresh_token) {
				storeTokens(data.access_token, data.refresh_token);
				window.dispatchEvent(new Event("auth:login"));
				router.push(afterSignIn);
			}
		} catch (err: any) {
			setError(apiErrorMessage(err, "Login failed. Please try again."));
			setErrorTrigger((prev) => prev + 1);
		} finally {
			setLoading(false);
		}
	};

	const handleVerify2FA = async (code: string = totpCode) => {
		setLoading(true);
		setError("");

		try {
			const response = await api.post("/auth/verify-2fa", {
				username,
				login_token: loginToken,
				code: code || undefined,
			});

			const { access_token, refresh_token } = response.data;

			storeTokens(access_token, refresh_token);

			window.dispatchEvent(new Event("auth:login"));
			router.push(afterSignIn);
		} catch (err: any) {
			setError(apiErrorMessage(err, "2FA verification failed."));
			setErrorTrigger((prev) => prev + 1);
		} finally {
			setLoading(false);
		}
	};

	// A complete code submits without a press of the button. An authenticator code waits a
	// moment first, since a backup code can begin with as many digits and is still being typed.
	// A code that was already sent is not sent again until it changes.
	const verifyRef = useRef(handleVerify2FA);
	const sentCodeRef = useRef("");
	useEffect(() => {
		verifyRef.current = handleVerify2FA;
	});
	useEffect(() => {
		if (
			totpCode.length === 0 ||
			totpCode === sentCodeRef.current ||
			!isCompleteTwoFactorCode(totpCode, codeLengths)
		) {
			return;
		}
		const delay =
			totpCode.length === codeLengths.backupCodeLength
				? 0
				: AUTHENTICATOR_SUBMIT_DELAY_MS;
		const timer = setTimeout(() => {
			sentCodeRef.current = totpCode;
			verifyRef.current(totpCode);
		}, delay);
		return () => clearTimeout(timer);
	}, [totpCode, codeLengths]);

	const handleWebAuthnAuth = async () => {
		setLoading(true);
		setError("");

		try {
			if (!webauthnOptions) {
				throw new Error(
					"This sign-in has no security key challenge. Please sign in again.",
				);
			}

			const credential = await navigator.credentials.get({
				publicKey: toRequestOptions(webauthnOptions),
			});

			if (!credential) {
				throw new Error(
					"WebAuthn authentication was cancelled or no credential found.",
				);
			}

			const response = await api.post("/auth/verify-2fa", {
				username,
				login_token: loginToken,
				credential: assertionToJson(credential as PublicKeyCredential),
			});

			const { access_token, refresh_token } = response.data;

			storeTokens(access_token, refresh_token);

			window.dispatchEvent(new Event("auth:login"));
			router.push(afterSignIn);
		} catch (err: any) {
			setError(
				apiErrorMessage(
					err,
					err?.message || "WebAuthn authentication failed.",
				),
			);
			setErrorTrigger((prev) => prev + 1);
		} finally {
			setLoading(false);
		}
	};

	const handlePhoneSignedIn = useCallback(
		(accessToken: string, refreshToken: string) => {
			storeTokens(accessToken, refreshToken);
			window.dispatchEvent(new Event("auth:login"));
			router.push(afterSignIn);
		},
		[router, afterSignIn],
	);

	const handleOIDCLogin = async (providerId: number) => {
		try {
			const response = await api.get(
				`/auth/oidc/authorize/${providerId}`,
			);
			// The state in the URL names the provider, so the callback needs nothing else.
			window.location.assign(response.data.authorization_url);
		} catch (err: any) {
			setError(apiErrorMessage(err, "Failed to initiate OIDC login"));
			setErrorTrigger((prev) => prev + 1);
		}
	};

	if (checkingForwardAuth) {
		return (
			<div className="min-h-screen flex items-center justify-center bg-background">
				<div className="flex flex-col items-center">
					<Loader2 className="w-12 h-12 animate-spin text-primary mb-4" />
					<p className="text-muted-foreground">
						Checking authentication...
					</p>
				</div>
			</div>
		);
	}

	return (
		<div className="min-h-screen relative flex items-center justify-center py-12 px-4 sm:px-6 lg:px-8 overflow-hidden bg-background">
			{/* Holographic grid background */}
			<HolographicGrid />

			{/* Login card */}
			<div className="relative w-full max-w-md z-10">
				<div className="text-center mb-8">
					<div className="inline-flex items-center justify-center w-20 h-20 rounded-2xl bg-gradient-to-br from-[#27272a] to-[#3b82f6] mb-6 shadow-2xl">
						<Film className="w-10 h-10 text-white" />
					</div>
					<h1 className="text-6xl font-bold logo-gradient mb-3">
						Kinora
					</h1>
					<p className="text-lg text-muted-foreground font-medium">
						Unified Media Management
					</p>
				</div>

				<div className="bg-card border border-border rounded-2xl shadow-2xl p-8 backdrop-blur-sm">
					<h2 className="text-2xl font-bold text-foreground mb-6 text-center">
						{requires2FA
							? "Two-Factor Authentication"
							: phoneSignIn
								? "Sign in with your phone"
								: "Welcome Back"}
					</h2>

					{phoneSignIn && !requires2FA ? (
						<PhoneSignIn
							onSignedIn={handlePhoneSignedIn}
							onCancel={() => setPhoneSignIn(false)}
						/>
					) : !requires2FA ? (
						<form className="space-y-6" onSubmit={handleSubmit}>
							{error && (
								<div
									key={errorTrigger}
									className="rounded-lg bg-destructive/10 border border-destructive/50 p-4 animate-shake"
								>
									<div className="text-sm text-destructive font-medium">
										{error}
									</div>
								</div>
							)}

							<div className="space-y-4">
								<div>
									<label
										htmlFor="username"
										className="block text-sm font-semibold text-foreground mb-2"
									>
										Username
									</label>
									<input
										id="username"
										name="username"
										type="text"
										required
										value={username}
										onChange={(e) =>
											setUsername(e.target.value)
										}
										className={cn(
											"w-full px-4 py-3 rounded-lg",
											"bg-background border-2 border-input",
											"text-foreground placeholder:text-muted-foreground",
											"focus:outline-none focus:border-primary focus:ring-4 focus:ring-ring/20",
											"transition-all duration-200",
										)}
										placeholder="Enter your username"
									/>
								</div>
								<div>
									<label
										htmlFor="password"
										className="block text-sm font-semibold text-foreground mb-2"
									>
										Password
									</label>
									<input
										id="password"
										name="password"
										type="password"
										required
										value={password}
										onChange={(e) =>
											setPassword(e.target.value)
										}
										className={cn(
											"w-full px-4 py-3 rounded-lg",
											"bg-background border-2 border-input",
											"text-foreground placeholder:text-muted-foreground",
											"focus:outline-none focus:border-primary focus:ring-4 focus:ring-ring/20",
											"transition-all duration-200",
										)}
										placeholder="Enter your password"
									/>
								</div>
							</div>

							<button
								type="submit"
								disabled={loading}
								className={cn(
									"w-full flex items-center justify-center gap-2 py-3 px-4 rounded-lg",
									"bg-gradient-to-r from-[#27272a] to-[#3b82f6]",
									"text-primary-foreground font-semibold text-base",
									"hover:shadow-lg hover:scale-[1.02]",
									"focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2",
									"disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:scale-100",
									"transition-all",
								)}
							>
								{loading ? (
									<>
										<Loader2 className="w-5 h-5 animate-spin" />
										Signing in...
									</>
								) : (
									<>
										<LogIn className="w-5 h-5" />
										Sign in
									</>
								)}
							</button>

							<button
								type="button"
								onClick={() => {
									setError("");
									setPhoneSignIn(true);
								}}
								className={cn(
									"w-full flex items-center justify-center gap-2 py-3 px-4 rounded-lg",
									"bg-background border-2 border-input",
									"text-foreground font-medium text-base",
									"hover:bg-accent hover:border-primary",
									"focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2",
									"transition-all",
								)}
							>
								<Smartphone className="w-5 h-5" />
								Sign in with your phone
							</button>

							{oidcProviders.length > 0 && (
								<>
									<div className="relative">
										<div className="absolute inset-0 flex items-center">
											<div className="w-full border-t border-border"></div>
										</div>
										<div className="relative flex justify-center text-sm">
											<span className="px-2 bg-card text-muted-foreground">
												Or continue with
											</span>
										</div>
									</div>

									<div className="space-y-3">
										{oidcProviders.map((provider) => (
											<button
												key={provider.id}
												type="button"
												onClick={() =>
													handleOIDCLogin(provider.id)
												}
												className={cn(
													"w-full flex items-center justify-center gap-2 py-3 px-4 rounded-lg",
													"bg-background border-2 border-input",
													"text-foreground font-medium text-base",
													"hover:bg-accent hover:border-primary",
													"focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2",
													"transition-all",
												)}
											>
												<Globe className="w-5 h-5" />
												{provider.button_text ||
													`Sign in with ${provider.name}`}
											</button>
										))}
									</div>
								</>
							)}

							{registrationEnabled && (
								<div className="text-center pt-4">
									<p className="text-sm text-muted-foreground">
										Don&apos;t have an account?{" "}
										<Link
											href="/register"
											className="font-semibold text-primary hover:text-primary/80 transition-colors"
										>
											Sign up
										</Link>
									</p>
								</div>
							)}
						</form>
					) : (
						<div className="space-y-6">
							{error && (
								<div
									key={errorTrigger}
									className="rounded-lg bg-destructive/10 border border-destructive/50 p-4 animate-shake"
								>
									<div className="text-sm text-destructive font-medium">
										{error}
									</div>
								</div>
							)}

							<p className="text-sm text-muted-foreground text-center">
								Please verify your identity using one of the
								following methods:
							</p>

							{totpEnabled && (
								<div className="space-y-4">
									<div>
										<label
											htmlFor="totp-code"
											className="block text-sm font-semibold text-foreground mb-2"
										>
											Authenticator or Backup Code
										</label>
										<input
											id="totp-code"
											name="totp-code"
											type="text"
											autoComplete="one-time-code"
											autoCapitalize="characters"
											enterKeyHint="go"
											onKeyDown={(event) => {
												if (
													event.key === "Enter" &&
													!loading &&
													isCompleteTwoFactorCode(
														totpCode,
														codeLengths,
													)
												) {
													handleVerify2FA();
												}
											}}
											value={totpCode}
											onChange={(e) =>
												setTotpCode(
													normalizeTwoFactorInput(
														e.target.value,
														codeLengths,
													),
												)
											}
											className={cn(
												"w-full px-4 py-3 rounded-lg text-center text-2xl tracking-widest",
												"bg-background border-2 border-input",
												"text-foreground placeholder:text-muted-foreground",
												"focus:outline-none focus:border-primary focus:ring-4 focus:ring-ring/20",
												"transition-all duration-200",
											)}
											placeholder={"0".repeat(
												codeLengths.totpCodeLength,
											)}
											autoFocus
										/>
										<p className="mt-2 text-xs text-muted-foreground">
											Enter the code from your
											authenticator app, or one of your
											backup codes.
										</p>
									</div>
									<button
										type="button"
										onClick={() => handleVerify2FA()}
										disabled={
											loading ||
											!isCompleteTwoFactorCode(
												totpCode,
												codeLengths,
											)
										}
										className={cn(
											"w-full flex items-center justify-center gap-2 py-3 px-4 rounded-lg",
											"bg-gradient-to-r from-[#27272a] to-[#3b82f6]",
											"text-primary-foreground font-semibold text-base",
											"hover:shadow-lg hover:scale-[1.02]",
											"focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2",
											"disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:scale-100",
											"transition-all",
										)}
									>
										{loading ? (
											<>
												<Loader2 className="w-5 h-5 animate-spin" />
												Verifying...
											</>
										) : (
											<>Verify Code</>
										)}
									</button>
								</div>
							)}

							{totpEnabled && webauthnEnabled && (
								<div className="relative">
									<div className="absolute inset-0 flex items-center">
										<div className="w-full border-t border-border"></div>
									</div>
									<div className="relative flex justify-center text-sm">
										<span className="px-2 bg-card text-muted-foreground">
											Or
										</span>
									</div>
								</div>
							)}

							{webauthnEnabled && (
								<button
									type="button"
									onClick={handleWebAuthnAuth}
									disabled={loading}
									className={cn(
										"w-full flex items-center justify-center gap-2 py-3 px-4 rounded-lg",
										"bg-background border-2 border-input",
										"text-foreground font-medium text-base",
										"hover:bg-accent hover:border-primary",
										"focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2",
										"disabled:opacity-50 disabled:cursor-not-allowed",
										"transition-all",
									)}
								>
									{loading ? (
										<>
											<Loader2 className="w-5 h-5 animate-spin" />
											Authenticating...
										</>
									) : (
										<>Use Security Key</>
									)}
								</button>
							)}

							<button
								type="button"
								onClick={() => {
									setRequires2FA(false);
									setTotpCode("");
									setError("");
								}}
								className="w-full text-sm text-muted-foreground hover:text-foreground transition-colors"
							>
								Back to login
							</button>
						</div>
					)}
				</div>
			</div>
		</div>
	);
}

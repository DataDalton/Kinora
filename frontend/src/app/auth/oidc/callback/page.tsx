"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import api, { storeTokens } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";

function OIDCCallbackContent() {
	const router = useRouter();
	const searchParams = useSearchParams();
	const [error, setError] = useState<string | null>(null);
	const [isProcessing, setIsProcessing] = useState(true);

	useEffect(() => {
		const handleCallback = async () => {
			try {
				const code = searchParams.get("code");
				const state = searchParams.get("state");

				if (!code || !state) {
					setError("Missing required parameters from OIDC provider");
					setIsProcessing(false);
					return;
				}

				// The state names the provider. A link started from the profile page is
				// finished with the signed-in account's token, which the api client sends.
				const response = await api.post("/auth/oidc/callback", {
					code,
					state,
				});

				if (response.data.linked) {
					router.push("/profile?section=security");
					return;
				}

				const { access_token, refresh_token } = response.data;

				storeTokens(access_token, refresh_token);

				window.dispatchEvent(new Event("auth:login"));
				router.push("/");
			} catch (err: any) {
				console.error("OIDC callback error:", err);
				setError(
					apiErrorMessage(
						err,
						"Failed to complete OIDC authentication",
					),
				);
				setIsProcessing(false);
			}
		};

		handleCallback();
	}, [searchParams, router]);

	if (error) {
		return (
			<div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-900 via-slate-800 to-slate-900">
				<div className="max-w-md w-full bg-white/5 backdrop-blur-xl rounded-2xl border border-white/10 p-8">
					<h1 className="text-2xl font-bold text-white mb-4">
						Authentication Failed
					</h1>
					<p className="text-red-400 mb-6">{error}</p>
					<button
						onClick={() => router.push("/login")}
						className="w-full py-3 bg-white/10 hover:bg-white/20 text-white rounded-lg transition-colors cursor-pointer"
					>
						Back to Login
					</button>
				</div>
			</div>
		);
	}

	return (
		<div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-900 via-slate-800 to-slate-900">
			<div className="max-w-md w-full bg-white/5 backdrop-blur-xl rounded-2xl border border-white/10 p-8">
				<div className="flex flex-col items-center">
					<div className="animate-spin rounded-full h-12 w-12 border-b-2 border-white mb-4"></div>
					<h2 className="text-xl font-semibold text-white mb-2">
						{isProcessing
							? "Completing authentication..."
							: "Redirecting..."}
					</h2>
					<p className="text-gray-400 text-center">Please wait</p>
				</div>
			</div>
		</div>
	);
}

function LoadingFallback() {
	return (
		<div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-900 via-slate-800 to-slate-900">
			<div className="max-w-md w-full bg-white/5 backdrop-blur-xl rounded-2xl border border-white/10 p-8">
				<div className="flex flex-col items-center">
					<div className="animate-spin rounded-full h-12 w-12 border-b-2 border-white mb-4"></div>
					<h2 className="text-xl font-semibold text-white mb-2">
						Loading...
					</h2>
					<p className="text-gray-400 text-center">Please wait</p>
				</div>
			</div>
		</div>
	);
}

export default function OIDCCallbackPage() {
	return (
		<Suspense fallback={<LoadingFallback />}>
			<OIDCCallbackContent />
		</Suspense>
	);
}

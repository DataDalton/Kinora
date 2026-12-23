"use client";

import { useState } from "react";
import {
	Loader2,
	Link as LinkIcon,
	Unlink,
	Shield,
	CheckCircle,
} from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useToast } from "@/components/toast/ToastProvider";
import { apiErrorMessage } from "@/lib/apiError";
import ConfirmModal from "@/components/ConfirmModal";
import { withCleanup } from "@/lib/withCleanup";

interface AuthProvider {
	id: number;
	user_id: number;
	provider_type: string;
	provider_name: string;
	provider_subject: string;
	provider_username?: string;
	linked_at: string;
	last_used_at: string;
}

interface OIDCProvider {
	id: number;
	name: string;
	button_text?: string;
}

export default function AuthProvidersSection() {
	const [unlinkingId, setUnlinkingId] = useState<number | null>(null);
	const [confirming, setConfirming] = useState<AuthProvider | null>(null);
	const [linkingId, setLinkingId] = useState<number | null>(null);
	const queryClient = useQueryClient();
	const toast = useToast();

	const providersQueryKey = ["auth", "me", "auth-providers"];

	const {
		data: providers = [],
		isPending: loading,
		error: loadError,
	} = useQuery<AuthProvider[]>({
		queryKey: providersQueryKey,
		queryFn: async () => {
			try {
				const response = await api.get("/auth/me/auth-providers");
				return response.data;
			} catch (err: any) {
				throw new Error(
					apiErrorMessage(err, "Failed to load auth providers"),
				);
			}
		},
		retry: false,
	});

	const error = loadError ? loadError.message : null;

	// Single sign-on providers set up on this server, offered for linking when the account
	// has no identity from them yet.
	const { data: ssoProviders = [] } = useQuery<OIDCProvider[]>({
		queryKey: ["auth", "oidc-providers"],
		queryFn: async () => (await api.get("/auth/oidc/providers")).data,
		retry: false,
	});
	const linkable = ssoProviders.filter(
		(sso) =>
			!providers.some(
				(linked) =>
					linked.provider_type === "oidc" &&
					linked.provider_name === sso.name,
			),
	);

	// The provider returns to the callback signed in as this account, which links the identity.
	const handleLink = async (providerId: number) => {
		try {
			setLinkingId(providerId);
			const response = await api.post(
				`/auth/me/link-provider/${providerId}`,
			);
			window.location.assign(response.data.authorization_url);
		} catch (err: any) {
			toast.error("Couldn't start linking", {
				description: apiErrorMessage(err, "Try again in a moment."),
			});
			setLinkingId(null);
		}
	};

	const handleUnlink = async (providerId: number) => {
		setConfirming(null);
		setUnlinkingId(providerId);
		await withCleanup(
			async () => {
				try {
					await api.delete(`/auth/me/auth-providers/${providerId}`);
				} catch (err: any) {
					toast.error("Couldn't unlink provider", {
						description: apiErrorMessage(
							err,
							"Make sure you have at least one authentication method.",
						),
					});
					return;
				}
				queryClient.setQueryData<AuthProvider[]>(
					providersQueryKey,
					(current) =>
						(current ?? []).filter((p) => p.id !== providerId),
				);
				toast.success("Provider unlinked");
			},
			() => setUnlinkingId(null),
		);
	};

	const getProviderDisplayName = (provider: AuthProvider) => {
		if (provider.provider_type === "forward_auth") {
			return `${provider.provider_name} (Forward Auth)`;
		}
		if (provider.provider_type === "oidc") {
			return `${provider.provider_name} (OIDC)`;
		}
		return provider.provider_name;
	};

	const getProviderIcon = (provider: AuthProvider) => {
		if (provider.provider_type === "forward_auth") {
			return <Shield className="w-5 h-5" />;
		}
		return <LinkIcon className="w-5 h-5" />;
	};

	if (loading) {
		return (
			<div className="bg-card border border-border rounded-lg p-6">
				<h2 className="text-xl font-bold text-foreground mb-4">
					Linked Authentication Providers
				</h2>
				<div className="flex items-center justify-center py-8">
					<Loader2 className="w-6 h-6 animate-spin text-primary" />
				</div>
			</div>
		);
	}

	return (
		<div className="bg-card border border-border rounded-lg p-6">
			<h2 className="text-xl font-bold text-foreground mb-2">
				Linked Authentication Providers
			</h2>
			<p className="text-sm text-muted-foreground mb-6">
				Manage authentication methods linked to your account
			</p>

			{error && (
				<div className="mb-4 p-4 bg-destructive/10 border border-destructive/50 rounded-lg">
					<p className="text-sm text-destructive">{error}</p>
				</div>
			)}

			{providers.length === 0 ? (
				<div className="text-center py-8 text-muted-foreground">
					<p className="text-sm">
						No external authentication providers linked
					</p>
					<p className="text-xs mt-2">
						You are currently using local username/password
						authentication
					</p>
				</div>
			) : (
				<div className="space-y-3">
					{providers.map((provider) => (
						<div
							key={provider.id}
							className={cn(
								"flex items-center justify-between p-4 rounded-lg",
								"bg-background border border-input",
								"transition-all",
							)}
						>
							<div className="flex items-center gap-3">
								<div className="p-2 rounded-lg bg-primary/10 text-primary">
									{getProviderIcon(provider)}
								</div>
								<div>
									<div className="flex items-center gap-2">
										<h3 className="font-semibold text-foreground">
											{getProviderDisplayName(provider)}
										</h3>
										<CheckCircle className="w-4 h-4 text-green-500" />
									</div>
									{provider.provider_username && (
										<p className="text-sm text-muted-foreground">
											{provider.provider_username}
										</p>
									)}
									<p className="text-xs text-muted-foreground mt-1">
										Last used:{" "}
										{new Date(
											provider.last_used_at,
										).toLocaleDateString()}
									</p>
								</div>
							</div>

							<button
								onClick={() => setConfirming(provider)}
								disabled={unlinkingId === provider.id}
								className={cn(
									"flex items-center gap-2 px-4 py-2 rounded-lg",
									"bg-destructive/10 hover:bg-destructive/20 text-destructive",
									"font-medium text-sm transition-all",
									"cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed",
								)}
							>
								{unlinkingId === provider.id ? (
									<>
										<Loader2 className="w-4 h-4 animate-spin" />
										Unlinking...
									</>
								) : (
									<>
										<Unlink className="w-4 h-4" />
										Unlink
									</>
								)}
							</button>
						</div>
					))}
				</div>
			)}

			{linkable.length > 0 && (
				<div className="mt-6 space-y-3">
					<h3 className="text-sm font-semibold text-foreground">
						Link another sign-in
					</h3>
					<div className="flex flex-wrap gap-3">
						{linkable.map((sso) => (
							<button
								key={sso.id}
								onClick={() => handleLink(sso.id)}
								disabled={linkingId !== null}
								className={cn(
									"flex items-center gap-2 px-4 py-2 rounded-lg",
									"bg-primary/10 hover:bg-primary/20 text-primary",
									"font-medium text-sm transition-all",
									"cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed",
								)}
							>
								{linkingId === sso.id ? (
									<Loader2 className="w-4 h-4 animate-spin" />
								) : (
									<LinkIcon className="w-4 h-4" />
								)}
								Link {sso.name}
							</button>
						))}
					</div>
				</div>
			)}

			<div className="mt-6 p-4 bg-muted/30 border border-border rounded-lg">
				<p className="text-xs text-muted-foreground">
					<strong>Note:</strong> You must have at least one
					authentication method (local password or linked provider) to
					access your account. If you unlink all external providers,
					make sure you have a password set.
				</p>
			</div>
			{confirming && (
				<ConfirmModal
					isOpen
					title="Unlink Provider"
					message={`Unlink ${getProviderDisplayName(confirming)}? It can no longer be used to sign in to your account.`}
					confirmText="Unlink"
					variant="danger"
					onConfirm={() => handleUnlink(confirming.id)}
					onCancel={() => setConfirming(null)}
				/>
			)}
		</div>
	);
}

"use client";

import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	AlertTriangle,
	CheckCircle2,
	Cloud,
	Download,
	Globe,
	House,
	Info,
	Loader2,
	Network,
	Radar,
	Server,
	ShieldCheck,
	XCircle,
} from "lucide-react";
import PageHeader from "@/components/PageHeader";
import { apiErrorMessage } from "@/lib/apiError";
import { pageWidthClass } from "@/lib/pageLayout";
import {
	checkFromBrowser,
	checkPublicAddress,
	formatFingerprint,
	getNetworkAccess,
	getNetworkSettings,
	NETWORK_ACCESS_QUERY_KEY,
	NETWORK_SETTINGS_QUERY_KEY,
	rootCertificateUrl,
	SERVER_IDENTITY_QUERY_KEY,
	updateNetworkSettings,
	type BrowserCheck,
	type NetworkAccess,
	type NetworkSettings,
	type NetworkSettingsUpdate,
	type PublicAddressCheck,
} from "@/lib/api/server";

const cardClass = "p-4 bg-accent/50 rounded-lg border border-border";
const inputClass =
	"flex-1 min-w-0 px-3 py-2 rounded-lg bg-background border border-border text-sm focus:outline-none focus:border-primary";
const buttonClass =
	"inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";
const secondaryButtonClass =
	"inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-background border border-border text-sm font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";

function Card({
	icon,
	title,
	description,
	children,
}: {
	icon: ReactNode;
	title: string;
	description: ReactNode;
	children?: ReactNode;
}) {
	return (
		<div className={cardClass}>
			<h3 className="font-semibold mb-1 flex items-center gap-2">
				{icon}
				{title}
			</h3>
			<div className="text-sm text-muted-foreground mb-3">
				{description}
			</div>
			{children}
		</div>
	);
}

function ResultLine({
	ok,
	warn,
	text,
}: {
	ok: boolean;
	warn?: boolean;
	text: string;
}) {
	const icon = ok ? (
		<CheckCircle2 className="w-4 h-4 text-green-500 shrink-0" />
	) : warn ? (
		<AlertTriangle className="w-4 h-4 text-amber-500 shrink-0" />
	) : (
		<XCircle className="w-4 h-4 text-destructive shrink-0" />
	);
	return (
		<p className="flex items-start gap-2 text-sm">
			{icon}
			<span>{text}</span>
		</p>
	);
}

function browserLine(result: BrowserCheck, address: string) {
	if (result === "sameServer")
		return (
			<ResultLine
				ok
				text={`This browser reaches ${address} and finds this server.`}
			/>
		);
	if (result === "otherServer")
		return (
			<ResultLine
				ok={false}
				text={`This browser reaches ${address}, but a different Kinora server answers there.`}
			/>
		);
	return (
		<ResultLine
			ok={false}
			warn
			text={`This browser could not reach ${address}. A device on the home network needs split DNS or NAT loopback for it.`}
		/>
	);
}

function ServerCheckResult({ result }: { result: PublicAddressCheck }) {
	if (!result.publicAddress)
		return <ResultLine ok={false} warn text={result.detail} />;
	const resolved = [...result.ipv4, ...result.ipv6];
	return (
		<div className="space-y-1">
			<ResultLine
				ok={result.resolves}
				text={
					result.resolves
						? `${result.host} resolves to ${resolved.join(", ")}.`
						: `${result.host} does not resolve from the server.`
				}
			/>
			{result.resolves && (
				<ResultLine
					ok={result.sameServer}
					warn={!result.answers}
					text={result.detail}
				/>
			)}
		</div>
	);
}

// Where the domain points, whether port 443 answers and which certificate Caddy serves for it.
export function AccessStatus({ access }: { access: NetworkAccess }) {
	const { host, dns, port, certificate, cloudflare } = access;
	if (!host || !dns) return null;
	const pointed = dns.addresses.join(", ");
	const lines: ReactNode[] = [];

	if (dns.scope === "unresolved") {
		lines.push(
			<ResultLine
				key="dns"
				ok={false}
				text={`${host} has no DNS record yet. Add an A record pointing at this server.`}
			/>,
		);
	} else if (dns.scope === "home") {
		lines.push(
			<ResultLine
				key="dns"
				ok={dns.pointsHere !== false}
				text={
					dns.pointsHere === false
						? `${host} points at ${pointed}, which isn't this server.`
						: `${host} points at ${pointed} on the home network, so it works on devices at home only.`
				}
			/>,
		);
	} else {
		lines.push(
			<ResultLine
				key="dns"
				ok={dns.pointsHere !== false}
				warn={dns.pointsHere === null}
				text={
					dns.pointsHere === false
						? `${host} points at ${pointed}, but this server's public address is ${dns.publicAddress}.`
						: dns.pointsHere === null
							? `${host} points at ${pointed}. This server's public address couldn't be read to compare.`
							: `${host} points at this server's public address, ${pointed}.`
				}
			/>,
		);
		const mapping = port.mapping;
		if (mapping.state === "mapped")
			lines.push(
				<ResultLine
					key="upnp"
					ok
					text="The router forwards port 443 to this server, set up by Kinora over UPnP."
				/>,
			);
		else if (mapping.state && mapping.state !== "off")
			lines.push(
				<ResultLine
					key="upnp"
					ok={false}
					warn
					text={
						mapping.error ??
						"Forward port 443 on the router to this server by hand."
					}
				/>,
			);
		if (port.answers !== null)
			lines.push(
				<ResultLine
					key="port"
					ok={port.answers}
					warn={!port.answers}
					text={
						port.answers
							? `Port 443 answers at ${dns.publicAddress}.`
							: "Port 443 couldn't be confirmed from inside the home network. Some routers don't loop their own address back, so the certificate below is the final answer."
					}
				/>,
			);
	}

	if (certificate) {
		const until = certificate.expiresAt
			? new Date(certificate.expiresAt).toLocaleDateString()
			: null;
		if (certificate.kind === "public")
			lines.push(
				<ResultLine
					key="certificate"
					ok
					text={`Certificate from ${certificate.issuer}${until ? `, valid until ${until}` : ""}. Every device trusts it.`}
				/>,
			);
		else if (certificate.kind === "kinora")
			lines.push(
				<ResultLine
					key="certificate"
					ok={dns.scope === "home" && !certificate.failure}
					warn={dns.scope !== "home" || !!certificate.failure}
					text={
						dns.scope === "home"
							? "Kinora's own certificate. Devices that trust this server show the padlock."
							: "Kinora's own certificate for now, until Let's Encrypt issues one."
					}
				/>,
			);
		else
			lines.push(
				<ResultLine
					key="certificate"
					ok={false}
					text="Caddy has no certificate for this domain yet."
				/>,
			);
		if (certificate.failure)
			lines.push(
				<ResultLine
					key="failure"
					ok={false}
					text={certificate.failure}
				/>,
			);
	}

	const record = cloudflare?.record;
	if (record)
		lines.push(
			<ResultLine
				key="cloudflare"
				ok={record.state !== "failed"}
				text={
					record.state === "failed"
						? `Cloudflare record not checked. ${record.error ?? ""}`.trim()
						: record.state === "updated"
							? `Cloudflare's A record moved to ${record.address}.`
							: `Cloudflare's A record is current at ${record.address}.`
				}
			/>,
		);

	return <div className="mt-3 space-y-1">{lines}</div>;
}

// Steps to install the downloaded certificate, per kind of device.
const TRUST_STEPS = [
	{
		id: "windows",
		label: "Windows",
		steps: [
			"Open the downloaded kinora-root.crt and choose Install Certificate.",
			"Pick Local Machine, then Place all certificates in the following store.",
			"Choose Trusted Root Certification Authorities and finish.",
			"Restart the browser.",
		],
	},
	{
		id: "mac",
		label: "Mac",
		steps: [
			"Open the downloaded kinora-root.crt, which adds it to Keychain Access.",
			"In Keychain Access, open the Caddy Local Authority certificate.",
			"Under Trust, set When using this certificate to Always Trust.",
		],
	},
	{
		id: "iphone",
		label: "iPhone and iPad",
		steps: [
			"Download the certificate in Safari and allow the profile.",
			"Open Settings, Profile Downloaded, and install it.",
			"Open Settings, General, About, Certificate Trust Settings, and turn on Caddy Local Authority.",
		],
	},
	{
		id: "android",
		label: "Android",
		steps: [
			"Download the certificate.",
			"Open Settings, Security and privacy, More security settings, Encryption and credentials.",
			"Choose Install a certificate, CA certificate, and pick kinora-root.crt.",
		],
	},
	{
		id: "linux",
		label: "Linux",
		steps: [
			"Copy kinora-root.crt to /usr/local/share/ca-certificates and run sudo update-ca-certificates.",
			"Firefox and Chrome keep their own list. Import it there under Settings, Certificates, Authorities.",
		],
	},
] as const;

type TrustDevice = (typeof TRUST_STEPS)[number]["id"];

function TrustSteps() {
	const [device, setDevice] = useState<TrustDevice>("windows");
	const chosen = TRUST_STEPS.find((entry) => entry.id === device)!;
	return (
		<div className="mt-3 space-y-2">
			<div
				role="tablist"
				aria-label="Device"
				className="flex flex-wrap gap-2"
			>
				{TRUST_STEPS.map((entry) => (
					<button
						key={entry.id}
						type="button"
						role="tab"
						aria-selected={entry.id === device}
						onClick={() => setDevice(entry.id)}
						className={
							entry.id === device
								? buttonClass
								: secondaryButtonClass
						}
					>
						{entry.label}
					</button>
				))}
			</div>
			<ol className="list-decimal pl-5 space-y-1 text-sm">
				{chosen.steps.map((step) => (
					<li key={step}>{step}</li>
				))}
			</ol>
		</div>
	);
}

// The fingerprint of the root certificate the TV app pins, in two rows of eight groups so it
// reads the same way as on the TV.
function Fingerprint({ sha256 }: { sha256: string }) {
	const groups = formatFingerprint(sha256);
	const half = Math.ceil(groups.length / 2);
	return (
		<div
			className="font-mono text-sm tracking-wider space-y-1"
			aria-label={`Fingerprint ${groups.join(" ")}`}
		>
			<p>{groups.slice(0, half).join(" ")}</p>
			<p>{groups.slice(half).join(" ")}</p>
		</div>
	);
}

// The server name, the .local name, the public domain with its checks, the LAN addresses the
// announcer reports, and the certificate devices install to trust this server.
export default function NetworkSection() {
	const queryClient = useQueryClient();
	const settings = useQuery<NetworkSettings>({
		queryKey: NETWORK_SETTINGS_QUERY_KEY,
		queryFn: getNetworkSettings,
		retry: false,
	});
	const hasDomain = !!settings.data?.publicAddress;
	const access = useQuery<NetworkAccess>({
		queryKey: NETWORK_ACCESS_QUERY_KEY,
		queryFn: getNetworkAccess,
		enabled: hasDomain,
		retry: false,
	});
	const [nameDraft, setNameDraft] = useState<string | null>(null);
	const [localDraft, setLocalDraft] = useState<string | null>(null);
	const [addressDraft, setAddressDraft] = useState<string | null>(null);
	const [tokenDraft, setTokenDraft] = useState("");
	const [browserResult, setBrowserResult] = useState<{
		address: string;
		result: BrowserCheck;
	} | null>(null);

	const save = useMutation({
		meta: { inlineError: true },
		mutationFn: (update: NetworkSettingsUpdate) =>
			updateNetworkSettings(update),
		onSuccess: (saved, update) => {
			queryClient.setQueryData(NETWORK_SETTINGS_QUERY_KEY, saved);
			void queryClient.invalidateQueries({
				queryKey: SERVER_IDENTITY_QUERY_KEY,
			});
			void queryClient.invalidateQueries({
				queryKey: NETWORK_ACCESS_QUERY_KEY,
			});
			if (update.name !== undefined) setNameDraft(null);
			if (update.localName !== undefined) setLocalDraft(null);
			if (update.publicAddress !== undefined) setAddressDraft(null);
			if (update.cloudflareToken !== undefined) setTokenDraft("");
		},
	});

	const check = useMutation({
		meta: { inlineError: true },
		mutationFn: async (data: NetworkSettings) => {
			setBrowserResult(null);
			void access.refetch();
			const fromServer = await checkPublicAddress();
			if (fromServer.publicAddress) {
				const fromBrowser = await checkFromBrowser(
					fromServer.publicAddress,
					data.serverId,
				);
				setBrowserResult({
					address: fromServer.publicAddress,
					result: fromBrowser,
				});
			}
			return fromServer;
		},
	});

	const data = settings.data;
	const name = nameDraft ?? data?.name ?? "";
	const localName = localDraft ?? data?.localName ?? "";
	const address = addressDraft ?? data?.publicAddress ?? "";
	const saveError = save.isError && (
		<p className="text-sm text-destructive mt-2">
			{apiErrorMessage(save.error, "The setting could not be saved.")}
		</p>
	);

	return (
		<div>
			<PageHeader
				width="wide"
				title="Network"
				description="How devices find this server at home and away"
				gradientFrom="blue-600/10"
				gradientVia="cyan-600/10"
				gradientTo="teal-600/10"
			/>
			<div className={`${pageWidthClass("wide")} py-8 space-y-4`}>
				{settings.isPending ? (
					<Loader2 className="w-6 h-6 animate-spin text-primary" />
				) : settings.isError || !data ? (
					<p className="text-sm text-destructive">
						{apiErrorMessage(
							settings.error,
							"The network settings could not be loaded.",
						)}
					</p>
				) : (
					<>
						<Card
							icon={<Server className="w-4 h-4" />}
							title="Server name"
							description="The name the TV app lists as Kinora on <name>. Leave it empty to use the host name."
						>
							<form
								className="flex flex-wrap gap-2"
								onSubmit={(event) => {
									event.preventDefault();
									save.mutate({ name });
								}}
							>
								<input
									aria-label="Server name"
									value={name}
									placeholder={data.defaultName}
									maxLength={63}
									onChange={(event) =>
										setNameDraft(event.target.value)
									}
									className={inputClass}
								/>
								<button
									type="submit"
									disabled={
										save.isPending || nameDraft === null
									}
									className={buttonClass}
								>
									Save
								</button>
							</form>
						</Card>

						<Card
							icon={<Network className="w-4 h-4" />}
							title="Local name"
							description={
								data.localHost
									? `Devices at home open https://${data.localHost}, which keeps working when the server's address changes.`
									: "The name devices at home open, before .local. Leave it empty to use kinora."
							}
						>
							<form
								className="flex flex-wrap items-center gap-2"
								onSubmit={(event) => {
									event.preventDefault();
									save.mutate({ localName });
								}}
							>
								<input
									aria-label="Local name"
									value={localName}
									placeholder={data.defaultLocalName}
									maxLength={63}
									spellCheck={false}
									autoCapitalize="none"
									onChange={(event) =>
										setLocalDraft(event.target.value)
									}
									className={inputClass}
								/>
								<span className="text-sm text-muted-foreground">
									.local
								</span>
								<button
									type="submit"
									disabled={
										save.isPending || localDraft === null
									}
									className={buttonClass}
								>
									Save
								</button>
							</form>
							{data.localHost &&
								data.localHost !==
									`${data.localName || data.defaultLocalName}.local` && (
									<div className="mt-3">
										<ResultLine
											ok={false}
											warn
											text={`Another server on this network already answers to ${data.localName || data.defaultLocalName}.local, so this one uses ${data.localHost}.`}
										/>
									</div>
								)}
						</Card>

						<Card
							icon={<Globe className="w-4 h-4" />}
							title="Public address"
							description="An optional domain, such as https://watch.example.com. Point it at your public address and forward port 443 for a Let's Encrypt certificate, or at this server's local address for use at home only."
						>
							<form
								className="flex flex-wrap gap-2"
								onSubmit={(event) => {
									event.preventDefault();
									save.mutate({ publicAddress: address });
								}}
							>
								<input
									aria-label="Public address"
									value={address}
									placeholder="https://watch.example.com"
									inputMode="url"
									spellCheck={false}
									autoCapitalize="none"
									onChange={(event) =>
										setAddressDraft(event.target.value)
									}
									className={inputClass}
								/>
								<button
									type="submit"
									disabled={
										save.isPending || addressDraft === null
									}
									className={buttonClass}
								>
									Save
								</button>
								<button
									type="button"
									onClick={() => check.mutate(data)}
									disabled={check.isPending || !hasDomain}
									className={secondaryButtonClass}
								>
									{check.isPending || access.isFetching ? (
										<Loader2 className="w-4 h-4 animate-spin" />
									) : (
										<Radar className="w-4 h-4" />
									)}
									Check
								</button>
							</form>
							{saveError}
							{access.data && (
								<AccessStatus access={access.data} />
							)}
							{access.isError && (
								<div className="mt-3">
									<ResultLine
										ok={false}
										text={apiErrorMessage(
											access.error,
											"The domain could not be checked.",
										)}
									/>
								</div>
							)}
							{(check.data || check.isError) && (
								<div className="mt-3 space-y-1">
									{check.data && (
										<ServerCheckResult
											result={check.data}
										/>
									)}
									{check.isError && (
										<ResultLine
											ok={false}
											text={apiErrorMessage(
												check.error,
												"The check could not run.",
											)}
										/>
									)}
									{browserResult &&
										browserLine(
											browserResult.result,
											browserResult.address,
										)}
								</div>
							)}
						</Card>

						<Card
							icon={<Cloud className="w-4 h-4" />}
							title="Cloudflare token"
							description="Optional, for a domain on Cloudflare. A token with the Edit zone DNS permission gets the domain a Let's Encrypt certificate through a DNS record, with no port to forward, and keeps its A record on this server's address when that changes."
						>
							<form
								className="flex flex-wrap gap-2"
								onSubmit={(event) => {
									event.preventDefault();
									save.mutate({
										cloudflareToken: tokenDraft,
									});
								}}
							>
								<input
									aria-label="Cloudflare token"
									type="password"
									value={tokenDraft}
									placeholder={
										data.cloudflareTokenSet
											? "Saved. Enter a new token to replace it"
											: "Cloudflare API token"
									}
									autoComplete="off"
									spellCheck={false}
									onChange={(event) =>
										setTokenDraft(event.target.value)
									}
									className={inputClass}
								/>
								<button
									type="submit"
									disabled={save.isPending || !tokenDraft}
									className={buttonClass}
								>
									Save
								</button>
								{data.cloudflareTokenSet && (
									<button
										type="button"
										onClick={() =>
											save.mutate({ cloudflareToken: "" })
										}
										disabled={save.isPending}
										className={secondaryButtonClass}
									>
										Remove
									</button>
								)}
							</form>
							{data.cloudflareTokenSet && (
								<div className="mt-3">
									<ResultLine ok text="A token is saved." />
								</div>
							)}
						</Card>

						<Card
							icon={<House className="w-4 h-4" />}
							title="On this network"
							description={
								!data.announcerRunning
									? "The LAN announcer is not running, so apps cannot find this server on the network by themselves. Start the lan-announcer service from the compose file."
									: !data.announcerSupported
										? "Docker runs in a virtual machine on this computer, so other devices cannot see the server announce itself. Apps connect by address instead."
										: "The server announces itself on the local network. The TV app lists it and tries these addresses first at home."
							}
						>
							{(data.localAddresses.length > 0 ||
								data.localHost) && (
								<ul className="space-y-1 text-sm font-mono">
									{data.localHost && (
										<li>https://{data.localHost}</li>
									)}
									{data.localAddresses.map((entry) => (
										<li key={entry}>{entry}</li>
									))}
								</ul>
							)}
							{data.onlyGatewayAddresses && (
								<div className="mt-3">
									<ResultLine
										ok={false}
										warn
										text={`Every device reaches the server from ${data.gatewayAddresses.join(", ")}, an address of Docker's own network. Docker replaces the address of each connection, as Docker Desktop and Docker's userland proxy do, so the server cannot tell devices at home from devices on the internet. No device counts as local, and the limits for away from home apply to all of them.`}
									/>
								</div>
							)}
						</Card>

						<Card
							icon={<ShieldCheck className="w-4 h-4" />}
							title="Trust this server"
							description="The local addresses, the .local name and a domain at home are served with a certificate from this server's own authority. Install it once on each device and browsers show the padlock with no warning. The TV app shows this fingerprint once instead. Trust it on the TV only when both match."
						>
							{data.rootCertificateSha256 ? (
								<>
									<Fingerprint
										sha256={data.rootCertificateSha256}
									/>
									<a
										href={rootCertificateUrl()}
										download="kinora-root.crt"
										className={`${buttonClass} mt-3`}
									>
										<Download className="w-4 h-4" />
										Download certificate
									</a>
									<TrustSteps />
								</>
							) : (
								<ResultLine
									ok={false}
									warn
									text="The certificate could not be read from Caddy. Check that the caddy service is running."
								/>
							)}
						</Card>

						<div className="flex items-start gap-3 p-4 rounded-lg border border-border">
							<Info className="w-5 h-5 text-muted-foreground shrink-0 mt-0.5" />
							<div className="text-sm text-muted-foreground space-y-2">
								<p className="font-medium text-foreground">
									Browsers and phones
								</p>
								<p>
									At home, the .local name follows the server
									when its address changes. Android browsers
									don&apos;t open .local names reliably, so
									Android phones use the address or a domain.
								</p>
								<p>
									Give the server a fixed address with a DHCP
									reservation on the router, so saved
									addresses and a domain pointing at it keep
									working.
								</p>
							</div>
						</div>
					</>
				)}
			</div>
		</div>
	);
}

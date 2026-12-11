"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Film, Loader2, User } from "lucide-react";
import {
	DISCOVERY_QUERY_KEY,
	getPerson,
	type FilmographyEntry,
	type PersonSource,
} from "@/lib/api/discovery";
import { watchImageUrl } from "@/lib/api/watch";
import WatchCard, { POSTER_CARD_WIDTH, cardVariantFor } from "./WatchCard";
import { WatchEmptyState } from "./WatchPageParts";
import { RequestCard } from "./WatchSearch";

function OwnedCredit({ entry }: { entry: FilmographyEntry }) {
	const poster = watchImageUrl(entry.posterPath, "w342");
	return (
		<li className="flex-shrink-0" style={{ width: POSTER_CARD_WIDTH }}>
			<Link
				href={`/watch/${entry.mediaType}/${entry.libraryId}`}
				prefetch={false}
				className="watch-card block rounded-xl p-1"
				aria-label={`${entry.title}, in your library`}
			>
				<div
					className="relative w-full overflow-hidden rounded-xl bg-muted"
					style={{ aspectRatio: "2 / 3" }}
				>
					{poster ? (
						// eslint-disable-next-line @next/next/no-img-element -- remote poster from the metadata provider
						<img
							src={poster}
							alt=""
							loading="lazy"
							className="absolute inset-0 w-full h-full object-cover"
						/>
					) : (
						<div className="absolute inset-0 flex items-center justify-center text-muted-foreground">
							<Film className="w-10 h-10" />
						</div>
					)}
					<span className="absolute top-2 left-2 px-2 py-0.5 rounded-md text-xs font-semibold bg-black/70 text-white">
						In library
					</span>
				</div>
				<p className="mt-2 font-medium truncate">{entry.title}</p>
				<p className="text-sm text-muted-foreground truncate">
					{entry.role ?? entry.year ?? " "}
				</p>
			</Link>
		</li>
	);
}

export default function PersonView({
	source,
	id,
}: {
	source: PersonSource;
	id: number;
}) {
	const { data, isPending, isError } = useQuery({
		queryKey: [DISCOVERY_QUERY_KEY, "person", source, id],
		queryFn: () => getPerson(source, id),
		staleTime: 5 * 60_000,
	});

	if (isPending) {
		return (
			<div
				className="flex items-center justify-center"
				style={{ minHeight: "100vh" }}
			>
				<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />
			</div>
		);
	}
	if (isError || !data) {
		return (
			<div
				className="flex flex-col items-center justify-center gap-4 text-center px-4"
				style={{ minHeight: "100vh" }}
			>
				<p className="text-lg text-muted-foreground">
					This person is not known here.
				</p>
				<Link
					href="/watch"
					data-spatial-default
					className="watch-focus px-5 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition"
				>
					Go to Home
				</Link>
			</div>
		);
	}

	const { person, library, filmography } = data;
	const photo = watchImageUrl(person.profilePath, "w342");
	const owned = filmography.filter((entry) => entry.libraryId !== null);
	const missing = filmography.filter((entry) => entry.libraryId === null);

	return (
		<div
			className="space-y-10"
			style={{ padding: "96px var(--watch-gutter) 48px" }}
		>
			<section className="flex flex-col sm:flex-row gap-6 items-start">
				<div
					className="flex-shrink-0 rounded-xl overflow-hidden bg-muted flex items-center justify-center"
					style={{ width: 180, aspectRatio: "2 / 3" }}
				>
					{photo ? (
						// eslint-disable-next-line @next/next/no-img-element -- person photo from the metadata provider
						<img
							src={photo}
							alt=""
							className="w-full h-full object-cover"
						/>
					) : (
						<User className="w-16 h-16 text-muted-foreground" />
					)}
				</div>
				<div className="min-w-0 space-y-3" style={{ maxWidth: 820 }}>
					<h1
						className="font-bold"
						style={{ fontSize: "clamp(2rem, 4vw, 3.25rem)" }}
					>
						{person.name}
					</h1>
					{(person.knownFor || person.birthday) && (
						<p className="text-muted-foreground">
							{[person.knownFor, person.birthday]
								.filter(Boolean)
								.join(" · ")}
						</p>
					)}
					{person.biography && (
						<p
							className="text-foreground/80"
							style={{ whiteSpace: "pre-line" }}
						>
							{person.biography}
						</p>
					)}
					{!data.providerReached && (
						<p className="text-sm text-muted-foreground">
							The rest of the filmography could not be loaded
							right now.
						</p>
					)}
				</div>
			</section>

			<section aria-label="In your library" className="space-y-4">
				<h2 className="text-2xl font-semibold">In your library</h2>
				{library.length === 0 ? (
					<WatchEmptyState
						compact
						icon={Film}
						title="Not in the library yet"
						text={`Nothing with ${person.name} is in the library yet.`}
					/>
				) : (
					<div className="flex flex-wrap gap-4">
						{library.map((card) => (
							<WatchCard
								key={`${card.mediaType}:${card.id}`}
								card={card}
								variant={cardVariantFor(card)}
								siblings={library}
							/>
						))}
					</div>
				)}
			</section>

			{filmography.length > 0 && (
				<section aria-label="Filmography" className="space-y-4">
					<h2 className="text-2xl font-semibold">Filmography</h2>
					<ul className="flex flex-wrap gap-4">
						{owned.map((entry) => (
							<OwnedCredit
								key={`${entry.mediaType}:${entry.externalId}`}
								entry={entry}
							/>
						))}
						{missing.map((entry) => (
							<RequestCard
								key={`${entry.mediaType}:${entry.externalId}`}
								result={{
									mediaType: entry.mediaType,
									externalId: entry.externalId,
									title: entry.title,
									year: entry.year,
									posterPath: entry.posterPath,
									overview: entry.overview,
									requestStatus: entry.requestStatus,
								}}
							/>
						))}
					</ul>
				</section>
			)}
		</div>
	);
}

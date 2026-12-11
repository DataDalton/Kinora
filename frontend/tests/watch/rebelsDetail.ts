// The Watch detail the server answers for the Star Wars Rebels release of
// backend/tests/rebelsLayout.py once its extras were linked and indexed. The special Spark of
// Rebellion and the animated shorts that TMDB lists in season 0 hold their featurettes, so the
// Extras section lists the other featurettes and Rebels Recon, each Recon featurette linked to
// the episode it is about.

export const EPISODE_TITLES = [
	"Droids in Distress",
	"Fighter Flight",
	"Rise of the Old Masters",
	"Breaking Ranks",
	"Out of Darkness",
	"Empire Day",
	"Gathering Forces",
	"Path of the Jedi",
	"Idiot's Array",
	"Vision of Hope",
	"Call to Action",
	"Rebel Resolve",
	"Fire Across the Galaxy",
];
const SPECIAL_TITLES = [
	"Spark of Rebellion",
	"The Machine in the Ghost",
	"Art Attack",
	"Entanglement",
	"Property of Ezra Bridger",
];
const RECON_SUBJECTS = ["Spark of Rebellion", ...EPISODE_TITLES.slice(0, 12)];

const episodeId = (season: number, number: number) => season * 100 + number;

function episode(
	season: number,
	number: number,
	title: string,
	playable: boolean,
) {
	const id = episodeId(season, number);
	return {
		id,
		mediaType: "episode",
		seasonNumber: season,
		episodeNumber: number,
		title,
		overview: null,
		stillPath: null,
		runtime: 22,
		airDate: null,
		progress: null,
		playable,
		versions: [],
		extras: recon.filter((extra) => extra.episodeId === id),
	};
}

function extra(
	id: number,
	title: string,
	group: string | null,
	episodeOf: number | null,
	durationSeconds: number,
) {
	return {
		id,
		kind: "featurette",
		title,
		seasonNumber: null,
		group,
		episodeId: episodeOf,
		durationSeconds,
		thumbnailUrl: null,
	};
}

const featurettes = [
	extra(501, "Rebels - The Ultimate Guide", null, null, 2650),
	extra(
		502,
		"Rebels Infiltrates Star Wars Celebration 2015",
		null,
		null,
		610,
	),
	extra(503, "Season 2 A Look Ahead", null, null, 340),
];
const recon = RECON_SUBJECTS.map((subject, index) =>
	extra(
		510 + index,
		`Inside ${subject}`,
		"Rebels Recon",
		subject === "Spark of Rebellion"
			? episodeId(0, 1)
			: episodeId(1, EPISODE_TITLES.indexOf(subject) + 1),
		420 + index * 7,
	),
).sort((a, b) => a.title.toLowerCase().localeCompare(b.title.toLowerCase()));

export const REBELS_EXTRAS = [...featurettes, ...recon];

export const REBELS_DETAIL = {
	title: "Star Wars Rebels",
	overview:
		"Set between the events of Revenge of the Sith and A New Hope, the crew of the Ghost fights the Empire.",
	year: 2014,
	genres: ["Animation", "Sci-Fi & Fantasy"],
	backdropPath: null,
	posterPath: null,
	trailerKey: null,
	playable: true,
	inLibrary: true,
	seasons: [
		{
			seasonNumber: 1,
			title: "Season 1",
			episodes: EPISODE_TITLES.map((title, index) =>
				episode(1, index + 1, title, true),
			),
			extras: [],
		},
		{
			seasonNumber: 0,
			title: "Specials",
			episodes: SPECIAL_TITLES.map((title, index) =>
				episode(0, index + 1, title, title !== "Art Attack"),
			),
			extras: [],
		},
	],
	extras: REBELS_EXTRAS,
	trailerExtraId: null,
};

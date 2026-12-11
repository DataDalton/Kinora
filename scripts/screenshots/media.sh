#!/bin/sh
# Writes the synthetic sample files the Watch screenshots play. run.sh runs it in the backend
# image, which ships ffmpeg, with the stack's data folder mounted at /kinora. The picture is a
# moving gradient and the sound two quiet tones, so nothing in them is anyone's work.
#
# /kinora/torrents/seed/movie.mkv     one film, used for every sample film
# /kinora/torrents/seed/episodes/     four episodes of one season, with Opening and End Credits
#                                     chapters so the player offers Skip intro and Up next
# /kinora/torrents/seed/movie-sd.mkv  the sample film at a lower resolution, a second version
# /kinora/torrents/seed/extra.mkv     a short clip copied in as featurettes and behind the scenes
set -eu

seed=/kinora/torrents/seed
movieSeconds=600
episodeSeconds=300
introStart=20
introEnd=60
creditsStart=260
extraSeconds=90

mkdir -p "$seed/episodes"
cd "$seed"

# One English subtitle line every eight seconds, shown for six. sh has no local variables, so
# the names here differ from the ones encode uses.
writeSubtitles() {
    subtitleSeconds=$1
    subtitleFile=$2
    : > "$subtitleFile"
    number=1
    start=2
    while [ "$start" -lt "$subtitleSeconds" ]; do
        end=$((start + 6))
        case $((number % 4)) in
            0) line="The lights over the harbour came on one by one." ;;
            1) line="We should go before the tide turns." ;;
            2) line="Did you hear that? Something is moving out there." ;;
            *) line="Stay close, and keep the lantern low." ;;
        esac
        printf '%d\n%s --> %s\n%s\n\n' "$number" "$(clock "$start")" "$(clock "$end")" "$line" >> "$subtitleFile"
        number=$((number + 1))
        start=$((start + 8))
    done
}

clock() {
    printf '%02d:%02d:%02d,000' $(($1 / 3600)) $(($1 % 3600 / 60)) $(($1 % 60))
}

# Encodes one file of the given length with a gradient picture, stereo tones, the subtitles
# and the chapters file.
encode() {
    seconds=$1
    colors=$2
    chapters=$3
    output=$4
    writeSubtitles "$seconds" subtitles.srt
    ffmpeg -hide_banner -loglevel error -y \
        -f lavfi -i "gradients=s=1280x720:r=24:speed=0.004:$colors:d=$seconds" \
        -f lavfi -i "aevalsrc=0.08*sin(2*PI*220*t)+0.05*sin(2*PI*330*t)|0.08*sin(2*PI*220*t)+0.05*sin(2*PI*277*t):s=48000:d=$seconds" \
        -i subtitles.srt -f ffmetadata -i "$chapters" \
        -map 0:v -map 1:a -map 2:s -map_metadata 3 -map_chapters 3 \
        -c:v libx264 -preset veryfast -crf 28 -pix_fmt yuv420p -g 48 \
        -c:a aac -b:a 128k -c:s srt \
        -metadata:s:a:0 language=eng -metadata:s:s:0 language=eng \
        "$output"
    rm -f subtitles.srt
}

cat > movie-chapters.txt <<EOF
;FFMETADATA1
[CHAPTER]
TIMEBASE=1/1
START=0
END=200
title=Arrival
[CHAPTER]
TIMEBASE=1/1
START=200
END=420
title=The Harbour
[CHAPTER]
TIMEBASE=1/1
START=420
END=$movieSeconds
title=Lanterns
EOF

cat > episode-chapters.txt <<EOF
;FFMETADATA1
[CHAPTER]
TIMEBASE=1/1
START=0
END=$introStart
title=Cold Open
[CHAPTER]
TIMEBASE=1/1
START=$introStart
END=$introEnd
title=Opening
[CHAPTER]
TIMEBASE=1/1
START=$introEnd
END=$creditsStart
title=Episode
[CHAPTER]
TIMEBASE=1/1
START=$creditsStart
END=$episodeSeconds
title=End Credits
EOF

encode "$movieSeconds" "c0=0x0b1d3a:c1=0x1f4e79:c2=0xd97706:c3=0x7c2d12:n=4" movie-chapters.txt movie.mkv
encode "$episodeSeconds" "c0=0x052e16:c1=0x0e7490:c2=0x4c1d95:n=3" episode-chapters.txt episode.mkv
rm -f movie-chapters.txt episode-chapters.txt

# The second version keeps the film's sound, subtitles and chapters and scales the picture down.
ffmpeg -hide_banner -loglevel error -y -i movie.mkv -map 0 -vf scale=640:360 \
    -c:v libx264 -preset veryfast -crf 30 -pix_fmt yuv420p -g 48 -c:a copy -c:s copy movie-sd.mkv

# The extra has a picture and sound only, like most featurettes.
ffmpeg -hide_banner -loglevel error -y \
    -f lavfi -i "gradients=s=1280x720:r=24:speed=0.006:c0=0x3b0764:c1=0xbe185d:c2=0xfbbf24:n=3:d=$extraSeconds" \
    -f lavfi -i "aevalsrc=0.06*sin(2*PI*262*t)|0.06*sin(2*PI*330*t):s=48000:d=$extraSeconds" \
    -c:v libx264 -preset veryfast -crf 28 -pix_fmt yuv420p -g 48 -c:a aac -b:a 128k \
    -metadata:s:a:0 language=eng extra.mkv

for number in 1 2 3 4; do
    cp episode.mkv "episodes/Sample Show - S01E0$number.mkv"
done
rm -f episode.mkv
echo "Wrote the sample film, its second version, an extra and $(ls episodes | wc -l | tr -d ' ') episodes"

/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#include "houseactions.h"
#include "monitor.h"

#include "bin/model/markerlistmodel.hpp"
#include "bin/projectclip.h"
#include "bin/projectitemmodel.h"
#include "core.h"
#include "doc/kdenlivedoc.h"
#include "mcp/mcpdispatcher.hpp"
#include "mcp/mcpscope.hpp"
#include "project/projectmanager.h"
#include "timeline2/model/timelineitemmodel.hpp"

#include <algorithm>

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QStandardPaths>
#include <QStringList>

namespace {

std::shared_ptr<TimelineItemModel> timeline()
{
    if (!pCore || !pCore->projectManager()) {
        return nullptr;
    }
    return pCore->projectManager()->getTimeline();
}

int videoClipAt(const std::shared_ptr<TimelineItemModel> &tl, int frame)
{
    int match = -1;
    for (int id : tl->getItemsInRange(-1, frame, frame + 1, false)) {
        if (!tl->isClip(id) || tl->isAudioTrack(tl->getClipTrackId(id))) {
            continue;
        }
        const int pos = tl->getClipPosition(id);
        if (pos <= frame && frame < pos + tl->getClipPlaytime(id)) {
            if (match >= 0) {
                return -1; // Overlapping pictures are ambiguous.
            }
            match = id;
        }
    }
    return match;
}

void rememberScrap(int inFrame, int outFrame, double fps)
{
    if (!pCore->currentDoc() || fps <= 0.0 || outFrame <= inFrame) {
        return;
    }
    const QString key = QStringLiteral("pixelcut_floor");
    const QString before = pCore->currentDoc()->getDocumentProperty(key);
    QJsonObject floor = QJsonDocument::fromJson(before.toUtf8()).object();
    QJsonArray scraps = floor.value(QStringLiteral("scraps")).toArray();
    scraps.append(QJsonObject{
        {QStringLiteral("in_sec"), qRound(inFrame / fps * 10.0) / 10.0},
        {QStringLiteral("out_sec"), qRound(outFrame / fps * 10.0) / 10.0},
    });
    floor.insert(QStringLiteral("scraps"), scraps);
    const QString after = QString::fromUtf8(QJsonDocument(floor).toJson(QJsonDocument::Compact));
    pCore->currentDoc()->setDocumentProperty(key, after);
    pCore->pushUndo([key, before]() {
            if (!pCore || !pCore->currentDoc()) {
                return false;
            }
            pCore->currentDoc()->setDocumentProperty(key, before);
            return true;
        },
        [key, after]() {
            if (!pCore || !pCore->currentDoc()) {
                return false;
            }
            pCore->currentDoc()->setDocumentProperty(key, after);
            return true;
        },
        QStringLiteral("On the floor"));
}

// Work only on the selected video lane and its linked audio. Stage Kdenlive
// undo functions until all moves and guide updates have succeeded.
bool editSpan(const std::shared_ptr<TimelineItemModel> &tl, int cid, int size)
{
    const int pos = tl->getClipPosition(cid);
    const int play = tl->getClipPlaytime(cid);
    const int sourceIn = tl->getClipIn(cid);
    const int delta = size - play;
    const int video = tl->getClipTrackId(cid);
    int partner = tl->getClipSplitPartner(cid);
    if (partner < 0) {
        for (int id : tl->getItemsInRange(-1, pos, pos + 1, false)) {
            if (id != cid && tl->isClip(id) && tl->isAudioTrack(tl->getClipTrackId(id)) && tl->getClipPosition(id) == pos
                && tl->getClipPlaytime(id) == play) {
                partner = id;
                break;
            }
        }
    }
    const int audio = partner < 0 ? -1 : tl->getClipTrackId(partner);
    if (!delta || size < 0 || tl->trackIsLocked(video) || (audio >= 0 && tl->trackIsLocked(audio)) ||
        !qFuzzyCompare(tl->getClipSpeed(cid), 1.0) || tl->hasMultipleSelection()) {
        return false;
    }
    QList<int> later;
    for (int id : tl->getItemsInRange(-1, pos, -1, false)) {
        if (!tl->isClip(id)) {
            return false;
        }
        const int track = tl->getClipTrackId(id);
        if (track != video && track != audio) {
            continue;
        }
        const int start = tl->getClipPosition(id);
        if (start + tl->getClipPlaytime(id) <= pos) {
            continue;
        }
        int mate = tl->getClipSplitPartner(id);
        if (mate < 0 && audio >= 0) {
            const int other = track == video ? audio : video;
            for (int candidate : tl->getItemsInRange(other, start, start + 1, false)) {
                if (tl->isClip(candidate) && tl->getClipPosition(candidate) == start && tl->getClipPlaytime(candidate) == tl->getClipPlaytime(id)) {
                    mate = candidate;
                    break;
                }
            }
        }
        if ((tl->isInGroup(id) || audio >= 0) && (mate < 0 || tl->getClipTrackId(mate) != (track == video ? audio : video) || tl->getClipPosition(mate) != start ||
            tl->getClipPlaytime(mate) != tl->getClipPlaytime(id))) {
            return false;
        }
        if (id == cid || id == partner) {
            continue;
        }
        if (start < pos + play || (track == audio && mate < 0)) {
            return false;
        }
        later.append(id);
    }
    std::sort(later.begin(), later.end(), [&](int a, int b) {
        return delta > 0 ? tl->getClipPosition(a) > tl->getClipPosition(b) : tl->getClipPosition(a) < tl->getClipPosition(b);
    });
    Fun undo = [] { return true; };
    Fun redo = [] { return true; };
    const auto shift = [&] {
        for (int id : std::as_const(later)) {
            const int dest = tl->getClipPosition(id) + delta;
            if (tl->requestClipMove(id, tl->getClipTrackId(id), dest, false, true, true, true, undo, redo) != TimelineModel::MoveSuccess) {
                return false;
            }
        }
        return true;
    };
    const auto resize = [&] {
        if (size == 0) {
            if (!tl->requestItemDeletion(cid, undo, redo, true)) {
                return false;
            }
            if (partner >= 0 && tl->isClip(partner) && !tl->requestItemDeletion(partner, undo, redo, true)) {
                return false;
            }
            return true;
        }
        for (int id : {cid, partner}) {
            int requested = size;
            if (id >= 0 && (!tl->requestItemResize(id, requested, true, true, undo, redo) || requested != size)) {
                return false;
            }
        }
        return true;
    };
    const auto guides = tl->getGuideModel();
    const double fps = pCore->getCurrentFps();
    const int end = pos + play;
    bool ok = delta > 0 ? shift() && resize() : resize() && shift();
    if (ok && guides) {
        QList<CommentedTime> toMove;
        for (const auto &mark : guides->getAllMarkers()) {
            const int frame = mark.time().frames(fps);
            if (frame >= end) {
                toMove.append(mark);
            } else if (frame >= pos + size && !guides->removeMarker(mark.time(), undo, redo)) {
                ok = false;
                break;
            }
        }
        if (delta > 0) {
            std::reverse(toMove.begin(), toMove.end());
        }
        if (ok && !toMove.isEmpty()) {
            ok = guides->moveMarkers(toMove, GenTime(end, fps), GenTime(end + delta, fps), undo, redo);
        }
    }
    if (!ok) {
        undo();
        return false;
    }
    pCore->pushUndo(undo, redo, QStringLiteral("Adjust beat"));
    if (delta < 0) {
        rememberScrap(sourceIn + size, sourceIn + play, fps);
    }
    return true;
}

QJsonObject criticCard()
{
    if (!pCore || !pCore->currentDoc()) {
        return {};
    }
    return QJsonDocument::fromJson(pCore->currentDoc()->getDocumentProperty(QStringLiteral("pixelcut_critic")).toUtf8()).object();
}

void storeCard(const QJsonObject &card)
{
    if (!pCore || !pCore->currentDoc()) {
        return;
    }
    pCore->currentDoc()->setDocumentProperty(QStringLiteral("pixelcut_critic"),
                                             QString::fromUtf8(QJsonDocument(card).toJson(QJsonDocument::Compact)));
}

} // namespace

bool HouseActions::holdPause(Monitor *monitor)
{
    const auto tl = timeline();
    if (!tl || !monitor) {
        return false;
    }
    const int cid = videoClipAt(tl, monitor->position());
    if (cid < 0) {
        return false;
    }
    const double fps = pCore->getCurrentFps();
    const int inFrame = tl->getClipIn(cid);
    const int play = tl->getClipPlaytime(cid);
    const auto binClip = pCore->projectItemModel()->getClipByBinID(tl->getClipBinId(cid));
    if (!binClip || fps <= 0) {
        return false;
    }
    int room = binClip->duration().frames(fps) - (inFrame + play);
    for (int id : tl->getItemsInRange(tl->getClipTrackId(cid), tl->getClipPosition(cid) + play, -1, false)) {
        if (tl->isClip(id) && id != cid && tl->getClipBinId(id) == tl->getClipBinId(cid) && tl->getClipIn(id) >= inFrame + play) {
            room = qMin(room, tl->getClipIn(id) - (inFrame + play));
        }
    }
    const int extra = qMin(room, qMax(1, qRound(0.5 * fps)));
    if (extra < 1) {
        return false;
    }
    PixelCutMcp::McpUndoMacro macro(pCore->undoStack(), QStringLiteral("Hold this pause"));
    if (!editSpan(tl, cid, play + extra)) {
        return false;
    }
    macro.commit();
    return true;
}

bool HouseActions::dropBeat(Monitor *monitor)
{
    const auto tl = timeline();
    if (!tl || !monitor) {
        return false;
    }
    const int frame = monitor->position();
    const int cid = videoClipAt(tl, frame);
    if (cid < 0) {
        return false;
    }
    PixelCutMcp::McpUndoMacro macro(pCore->undoStack(), QStringLiteral("Drop this beat"));
    if (!editSpan(tl, cid, 0)) {
        return false;
    }
    macro.commit();
    return true;
}

bool HouseActions::askCritic(Monitor *monitor)
{
    const QJsonObject existing = criticCard();
    if (existing.value(QStringLiteral("pending")).toBool()) {
        return false;
    }
    const auto tl = timeline();
    if (!tl || !pCore->currentDoc()) {
        return false;
    }
    const double fps = pCore->getCurrentFps();
    const auto guides = pCore->currentDoc()->getGuideModel(pCore->currentTimelineId());
    QJsonArray notes;
    if (guides) {
        const QList<CommentedTime> markers = guides->getAllMarkers();
        for (int index = 0; index < markers.size(); ++index) {
            const int start = markers.at(index).time().frames(fps);
            const int end = index + 1 < markers.size() ? markers.at(index + 1).time().frames(fps) : tl->duration();
            const double seconds = qMax(0, end - start) / fps;
            QJsonArray flags;
            if (seconds < 0.4) {
                flags.append(QStringLiteral("very short"));
            }
            notes.append(QJsonObject{
                {QStringLiteral("role"), markers.at(index).comment()},
                {QStringLiteral("start_sec"), qRound(start / fps * 1000.0) / 1000.0},
                {QStringLiteral("end_sec"), qRound(end / fps * 1000.0) / 1000.0},
                {QStringLiteral("duration_sec"), qRound(seconds * 1000.0) / 1000.0},
                {QStringLiteral("flags"), flags},
            });
        }
    }
    if (notes.isEmpty()) {
        storeCard({{QStringLiteral("lines"), QJsonArray()}, {QStringLiteral("pending"), false}, {QStringLiteral("out"), true}});
        return false;
    }
    const QString python = QStringLiteral("/Users/aaryn/Projects/pixelcut/mcp/.venv/bin/python");
    const QString script = QStringLiteral("/Users/aaryn/Projects/pixelcut/mcp/scripts/ask_critic.py");
    if (!QFileInfo::exists(python) || !QFileInfo::exists(script)) {
        storeCard({{QStringLiteral("lines"), QJsonArray()}, {QStringLiteral("pending"), false}, {QStringLiteral("out"), true}});
        return false;
    }
    const QString notesPath = QDir::tempPath() + QStringLiteral("/pixelcut-critic-notes.json");
    QFile notesFile(notesPath);
    if (!notesFile.open(QIODevice::WriteOnly | QIODevice::Truncate)) {
        storeCard({{QStringLiteral("lines"), QJsonArray()}, {QStringLiteral("pending"), false}, {QStringLiteral("out"), true}});
        return false;
    }
    notesFile.write(QJsonDocument(notes).toJson(QJsonDocument::Compact));
    notesFile.close();

    QProcess process;
    QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
    env.insert(QStringLiteral("PYTHONPATH"), QStringLiteral("/Users/aaryn/Projects/pixelcut/mcp/src"));
    process.setProcessEnvironment(env);
    process.setWorkingDirectory(QStringLiteral("/Users/aaryn/Projects/pixelcut/mcp"));
    process.start(python, {script, notesPath});
    if (!process.waitForStarted(5000) || !process.waitForFinished(120000) || process.exitCode() != 0) {
        storeCard({{QStringLiteral("lines"), QJsonArray()}, {QStringLiteral("pending"), false}, {QStringLiteral("out"), true}});
        return false;
    }
    const QJsonObject reply = QJsonDocument::fromJson(process.readAllStandardOutput()).object();
    QStringList roles;
    for (const QJsonValue &note : notes) {
        roles.append(note.toObject().value(QStringLiteral("role")).toString());
    }
    QJsonArray lines;
    for (const QJsonValue &value : reply.value(QStringLiteral("lines")).toArray()) {
        const QJsonObject line = value.toObject();
        if (roles.contains(line.value(QStringLiteral("guide")).toString())) {
            lines.append(line);
        }
        if (lines.size() == 3) {
            break;
        }
    }
    storeCard({{QStringLiteral("lines"), lines}, {QStringLiteral("pending"), true}, {QStringLiteral("model"), QStringLiteral("qwen2.5:7b")}});
    Q_UNUSED(monitor)
    return true;
}

bool HouseActions::acceptLine(int index)
{
    const QJsonObject card = criticCard();
    const QJsonArray lines = card.value(QStringLiteral("lines")).toArray();
    if (!card.value(QStringLiteral("pending")).toBool() || index < 0 || index >= lines.size()) {
        return false;
    }
    const QJsonObject line = lines.at(index).toObject();
    const QString action = line.value(QStringLiteral("action")).toString();
    const QString guide = line.value(QStringLiteral("guide")).toString();
    const auto tl = timeline();
    if (!tl) {
        return false;
    }
    const auto guides = pCore->currentDoc()->getGuideModel(pCore->currentTimelineId());
    int frame = 0;
    bool found = false;
    const double fps = pCore->getCurrentFps();
    if (guides) {
        for (const CommentedTime &marker : guides->getAllMarkers()) {
            if (marker.comment() == guide) {
                frame = marker.time().frames(fps);
                found = true;
                break;
            }
        }
    }
    if (!found) {
        return false;
    }
    const int cid = videoClipAt(tl, frame);
    if (cid < 0) {
        return false;
    }
    if (action == QLatin1String("hold")) {
        guides->addMarker(GenTime(tl->getClipPosition(cid), fps), QStringLiteral("hold ") + guide, 0);
    } else if (action == QLatin1String("in the way")) {
        PixelCutMcp::McpUndoMacro macro(pCore->undoStack(), QStringLiteral("Accept: lift ") + guide);
        if (!editSpan(tl, cid, 0)) {
            return false;
        }
        macro.commit();
    } else if (action == QLatin1String("trim")) {
        const int play = tl->getClipPlaytime(cid);
        const int kept = qMax(qRound(fps * 0.4), int(play * 0.7));
        if (kept >= play) {
            return false;
        }
        PixelCutMcp::McpUndoMacro macro(pCore->undoStack(), QStringLiteral("Accept: trim ") + guide);
        if (!editSpan(tl, cid, kept)) {
            return false;
        }
        macro.commit();
    } else {
        return false;
    }
    QJsonObject answered = card;
    answered.insert(QStringLiteral("pending"), false);
    answered.insert(QStringLiteral("accepted"), true);
    storeCard(answered);
    return true;
}

bool HouseActions::refuseCard()
{
    QJsonObject card = criticCard();
    if (!card.value(QStringLiteral("pending")).toBool()) {
        return false;
    }
    card.insert(QStringLiteral("pending"), false);
    card.insert(QStringLiteral("accepted"), false);
    storeCard(card);
    return true;
}

bool HouseActions::premiere()
{
    if (!pCore || !pCore->currentDoc()) {
        return false;
    }
    const QString projectPath = pCore->currentDoc()->url().toLocalFile();
    QFileInfo project(projectPath);
    if (!project.exists()) {
        return false;
    }
    const QString outPath = project.absolutePath() + QLatin1Char('/') + project.completeBaseName() + QStringLiteral("_premiere.mp4");
    PixelCutMcp::McpDispatcher dispatcher(QStringLiteral("house"));
    const auto result = dispatcher.dispatch(QStringLiteral("render.start"), QJsonObject{
        {QStringLiteral("output_path"), outPath},
        {QStringLiteral("wait"), false},
    });
    QJsonObject note = criticCard();
    note.insert(QStringLiteral("premiere"), result.ok ? outPath : result.errorMessage);
    storeCard(note);
    return result.ok;
}

/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#pragma once

class Monitor;

/** Editorial acts the house can perform on the open timeline. */
namespace HouseActions {

bool holdPause(Monitor *monitor);
bool dropBeat(Monitor *monitor);
/** @return false when the critic cannot be asked. The card on the project says why. */
bool askCritic(Monitor *monitor);
bool acceptLine(int index);
bool refuseCard();
/** Starts the existing render of the locked timeline. */
bool premiere();

}

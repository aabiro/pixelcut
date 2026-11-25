/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#include "mcpscope.hpp"
#include "doc/docundostack.hpp"

#include <QMutex>
#include <QMutexLocker>

namespace PixelCutMcp {

std::atomic<int> McpAutomationScope::s_depth{0};

namespace {
QMutex &scopeMutex()
{
    static QMutex m;
    return m;
}
QString &policyStorage()
{
    static QString p = QStringLiteral("auto_accept");
    return p;
}
QStringList &warningsStorage()
{
    static QStringList w;
    return w;
}
} // namespace

McpAutomationScope::McpAutomationScope(QString policy)
{
    QMutexLocker lock(&scopeMutex());
    m_prevPolicy = policyStorage();
    policyStorage() = std::move(policy);
    if (s_depth.fetch_add(1) == 0) {
        warningsStorage().clear();
    }
}

McpAutomationScope::~McpAutomationScope()
{
    QMutexLocker lock(&scopeMutex());
    policyStorage() = m_prevPolicy;
    s_depth.fetch_sub(1);
}

bool McpAutomationScope::isActive()
{
    return s_depth.load() > 0;
}

QString McpAutomationScope::currentPolicy()
{
    QMutexLocker lock(&scopeMutex());
    return policyStorage();
}

void McpAutomationScope::addWarning(const QString &warning)
{
    QMutexLocker lock(&scopeMutex());
    warningsStorage().append(warning);
}

QStringList McpAutomationScope::takeWarnings()
{
    QMutexLocker lock(&scopeMutex());
    QStringList out = warningsStorage();
    warningsStorage().clear();
    return out;
}

McpUndoMacro::McpUndoMacro(std::shared_ptr<DocUndoStack> stack, const QString &label)
    : m_stack(std::move(stack))
{
    if (m_stack) {
        m_initialIndex = m_stack->index();
        m_stack->beginMacro(QStringLiteral("MCP: %1").arg(label));
        m_active = true;
    }
}

void McpUndoMacro::commit()
{
    if (m_active && m_stack && !m_committed) {
        m_stack->endMacro();
        m_committed = true;
        m_active = false;
    }
}

McpUndoMacro::~McpUndoMacro()
{
    if (m_active && m_stack && !m_committed) {
        m_stack->endMacro();
        if (m_stack->index() > m_initialIndex && m_stack->canUndo()) {
            m_stack->undo();
        }
        m_active = false;
    }
}

} // namespace PixelCutMcp

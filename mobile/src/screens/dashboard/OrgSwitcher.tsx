/**
 * DataSail 移动端 — 工作台顶部组织切换器（orgspace P4-J）
 *
 * 触发 chip（当前上下文名+角色徽标）→ Modal 列表：个人空间恒首位 + 我参与的组织。
 * 选中即写 storage.current_org_id 并触发全量刷新（00 文档 §7：
 * 切组织 = 改本地存储 + 清缓存刷新；RN 等价实现 = onSwitched 回调重拉所有 useApiQuery）。
 *
 * 纯逻辑抽在 orgSwitcherLogic.ts（单测覆盖）；本组件只做接线与渲染。
 */

import React, {useCallback, useEffect, useState} from 'react';
import {
  ActivityIndicator,
  FlatList,
  Modal,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';

import {orgsApi} from '../../api/orgs';
import type {Org} from '../../api/orgs';
import {getCurrentOrgId, setCurrentOrgId} from '../../storage/secureStore';
import {colors, radius, spacing, touch, type as typeToken} from '../../theme';
import {
  buildOrgOptions,
  currentContextLabel,
  currentContextRoleLabel,
  switchOrgContext,
  type OrgOption,
} from './orgSwitcherLogic';

export function OrgSwitcher({
  onContextChange,
}: {
  /** 切换完成回调：Dashboard 据此全量重拉四路查询 */
  onContextChange: () => void;
}): React.JSX.Element {
  const [visible, setVisible] = useState(false);
  const [orgs, setOrgs] = useState<Org[] | null>(null);
  const [currentId, setCurrentId] = useState<number | null>(null);
  const [switching, setSwitching] = useState(false);

  /** 打开弹层时现拉列表 + 当前值（storage 可能在挂载后被别处改动，不缓存陈旧态） */
  useEffect(() => {
    if (!visible) {
      return;
    }
    let alive = true;
    setOrgs(null);
    getCurrentOrgId().then(id => {
      if (alive) {
        setCurrentId(id);
      }
    });
    orgsApi
      .list()
      .then(r => {
        if (alive) {
          setOrgs(r.orgs);
        }
      })
      .catch(() => {
        // 失败降级：下拉只剩个人空间（对齐 Web「静默收起」哲学），不阻塞切换
        if (alive) {
          setOrgs([]);
        }
      });
    return () => {
      alive = false;
    };
  }, [visible]);

  const applySwitch = useCallback(
    (target: number | null) => {
      if (switching) {
        return;
      }
      setSwitching(true);
      switchOrgContext(target, {
        getCurrent: () => currentId,
        setCurrent: setCurrentOrgId,
        onSwitched: () => {
          setVisible(false);
          setSwitching(false);
          onContextChange();
        },
      }).catch(() => {
        // 存储异常不阻断 UI：关弹层回到当前态
        setSwitching(false);
        setVisible(false);
      });
    },
    [currentId, onContextChange, switching],
  );

  const renderOption = ({item}: {item: OrgOption}) => {
    const selected = item.orgId === currentId;
    return (
      <TouchableOpacity
        style={[styles.optionRow, selected ? styles.optionSelected : null]}
        activeOpacity={0.7}
        disabled={switching}
        onPress={() => applySwitch(item.orgId)}
        accessibilityRole="button"
        accessibilityLabel={`切换到 ${item.name}`}
        testID="org-option">
        <Text
          style={[
            styles.optionName,
            selected ? styles.optionNameSelected : null,
          ]}
          numberOfLines={1}>
          {item.name}
        </Text>
        {item.role ? (
          <View style={styles.roleBadge}>
            <Text style={styles.roleBadgeText}>{roleLabelOf(item.role)}</Text>
          </View>
        ) : null}
        {selected ? <Text style={styles.checkMark}>✓</Text> : null}
      </TouchableOpacity>
    );
  };

  const options = orgs === null ? [] : buildOrgOptions(orgs);

  return (
    <View>
      {/* 触发 chip：当前上下文名 + 角色徽标 + ▾ */}
      <TouchableOpacity
        style={styles.chip}
        activeOpacity={0.75}
        onPress={() => setVisible(true)}
        accessibilityRole="button"
        accessibilityLabel="切换个人空间或组织"
        testID="org-switcher-trigger">
        <Text style={styles.chipName} numberOfLines={1}>
          {currentContextLabel(orgs ?? [], currentId)}
        </Text>
        {(() => {
          const role = currentContextRoleLabel(orgs ?? [], currentId);
          return role ? (
            <View style={styles.roleBadge}>
              <Text style={styles.roleBadgeText}>{role}</Text>
            </View>
          ) : null;
        })()}
        <Text style={styles.chipArrow}>▾</Text>
      </TouchableOpacity>

      <Modal
        visible={visible}
        transparent
        animationType="fade"
        onRequestClose={() => setVisible(false)}>
        {/* 点遮罩关闭 */}
        <TouchableOpacity
          style={styles.overlay}
          activeOpacity={1}
          onPress={() => setVisible(false)}
          testID="org-switcher-overlay">
          <View style={styles.sheet}>
            <Text style={styles.sheetTitle}>切换空间</Text>
            {orgs === null ? (
              <View style={styles.loadingBox}>
                <ActivityIndicator color={colors.primary} />
              </View>
            ) : (
              <FlatList
                data={options}
                keyExtractor={o =>
                  o.orgId === null ? 'personal' : `org-${o.orgId}`
                }
                renderItem={renderOption}
                ListEmptyComponent={
                  <Text style={styles.emptyHint}>暂未加入任何组织</Text>
                }
              />
            )}
          </View>
        </TouchableOpacity>
      </Modal>
    </View>
  );
}

/** 徽标文案映射（与 orgSwitcherLogic.currentContextRoleLabel 同表；组件内就近用） */
function roleLabelOf(role: OrgOption['role']): string {
  const labels: Record<string, string> = {
    owner: '所有者',
    admin: '管理员',
    editor: '编辑者',
    viewer: '只读',
  };
  return (role && labels[role]) || '';
}

const styles = StyleSheet.create({
  chip: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'flex-start',
    maxWidth: 220,
    minHeight: touch.minTarget - 8,
    borderRadius: radius.card,
    backgroundColor: colors.card,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.xs,
  },
  chipName: {
    ...typeToken.body,
    fontWeight: '600',
    color: colors.text,
    maxWidth: 140,
  },
  chipArrow: {
    marginLeft: spacing.xs,
    color: colors.textSub,
    fontSize: 12,
  },
  overlay: {
    flex: 1,
    backgroundColor: 'rgba(0,0,0,0.35)',
    justifyContent: 'center',
    paddingHorizontal: spacing.xl,
  },
  sheet: {
    backgroundColor: colors.card,
    borderRadius: radius.card,
    maxHeight: 420,
    paddingTop: spacing.lg,
    paddingBottom: spacing.sm,
  },
  sheetTitle: {
    ...typeToken.title,
    color: colors.text,
    paddingHorizontal: spacing.lg,
    marginBottom: spacing.sm,
  },
  loadingBox: {
    alignItems: 'center',
    paddingVertical: spacing.xl,
  },
  optionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: touch.rowMinHeight,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
  },
  optionSelected: {
    backgroundColor: colors.bg,
  },
  optionName: {
    ...typeToken.body,
    color: colors.text,
    flexShrink: 1,
  },
  optionNameSelected: {
    fontWeight: '700',
  },
  roleBadge: {
    marginLeft: 'auto',
    borderRadius: 999,
    backgroundColor: colors.bg,
    paddingHorizontal: spacing.sm,
    paddingVertical: 2,
  },
  roleBadgeText: {
    fontSize: 11,
    color: colors.textSub,
  },
  checkMark: {
    marginLeft: spacing.sm,
    color: colors.primary,
    fontSize: 14,
    fontWeight: '700',
  },
  emptyHint: {
    ...typeToken.caption,
    color: colors.textSub,
    textAlign: 'center',
    paddingVertical: spacing.lg,
  },
});

export default OrgSwitcher;

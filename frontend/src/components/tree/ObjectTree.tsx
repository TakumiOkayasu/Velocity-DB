import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { connectionProfileProvider } from '../../api/providers';
import { createSavedConnection } from '../../connections/createSavedConnection';
import { normalizeProfile } from '../../connections/normalizeProfile';
import { useConnectionFeedback } from '../../hooks/useConnectionFeedback';
import { ErrorDetailDialog } from '../dialogs/ErrorDetailDialog';
import { applyConnectionMigration } from '../../store/connectionMigration';
import { useConnectionActions, useConnectionStore } from '../../store/connectionStore';
import { type SavedConnectionProfile } from '../../types';
import {
  collectFolderPaths,
  countFolderProfiles,
  type FolderTreeNode,
  groupProfilesByFolder,
} from '../../utils/groupProfilesByFolder';
import { RenderMeasure } from '../../utils/perfMarks';
import { pruneCollapsedFolders } from '../../utils/pruneCollapsedFolders';
import type { ExpandableType } from '../../utils/treeNode';
import { DialogOverlay } from '../common/DialogOverlay';
import { FOLDER_INDENT_PX, FolderNode } from './FolderNode';
import styles from './ObjectTree.module.css';
import { ProfileNode } from './ProfileNode';

interface ObjectTreeProps {
  filter: string;
  onTableOpen?: (tableName: string, tableType: ExpandableType, connectionId?: string) => void;
}

export function ObjectTree(props: ObjectTreeProps) {
  return (
    <RenderMeasure target="object-tree">
      <ObjectTreeContent {...props} />
    </RenderMeasure>
  );
}

function ObjectTreeContent({ filter, onTableOpen }: ObjectTreeProps) {
  const { connections, profileVersion } = useConnectionStore(
    useShallow((state) => ({
      connections: state.connections,
      profileVersion: state.profileVersion,
    }))
  );
  const { addConnection, cancelConnection } = useConnectionActions();
  const {
    error: connectionError,
    dismissError,
    reportError,
    reportResult,
  } = useConnectionFeedback();
  const attemptRef = useRef(0);
  const [profileTree, setProfileTree] = useState(() => groupProfilesByFolder([]));
  const [confirmingProfile, setConfirmingProfile] = useState<SavedConnectionProfile | null>(null);
  const [isConnecting, setIsConnecting] = useState(false);
  const [collapsedFolders, setCollapsedFolders] = useState<Set<string>>(() => new Set());
  const [previousTree, setPreviousTree] = useState(profileTree);

  // Prune against the tree React will render, not intermediate batched responses.
  if (previousTree !== profileTree) {
    setPreviousTree(profileTree);
    const next = pruneCollapsedFolders(collapsedFolders, collectFolderPaths(profileTree.folders));
    if (next) setCollapsedFolders(next);
  }

  // oxlint-disable-next-line react-hooks/exhaustive-deps -- profileVersion is an intentional re-fetch trigger
  useEffect(() => {
    let ignore = false;
    const fetchProfiles = async () => {
      try {
        const result = await connectionProfileProvider.getConnectionProfiles();
        // A newer profileVersion may start another request before this one resolves.
        if (ignore) return;
        setProfileTree(groupProfilesByFolder(result.profiles.map(normalizeProfile)));
      } catch (error) {
        console.error('Failed to fetch profiles:', error);
      }
    };
    fetchProfiles();
    return () => {
      ignore = true;
    };
  }, [profileVersion]);

  // Lookup map: profile.id → active Connection. Profile-derived connections carry profileId
  // (set in handleConfirm below); ad-hoc connections lack it and are not shown on profile rows.
  // Required to avoid same-name collision across folders (#414).
  const connectionByProfileId = useMemo(() => {
    const map = new Map<string, (typeof connections)[number]>();
    for (const c of connections) {
      if (c.isActive && c.profileId) map.set(c.profileId, c);
    }
    return map;
  }, [connections]);

  const toggleFolder = useCallback((folderPath: string) => {
    setCollapsedFolders((prev) => {
      const next = new Set(prev);
      if (next.has(folderPath)) {
        next.delete(folderPath);
      } else {
        next.add(folderPath);
      }
      return next;
    });
  }, []);

  const handleProfileClick = useCallback((profile: SavedConnectionProfile) => {
    setConfirmingProfile(profile);
  }, []);

  const renderProfile = useCallback(
    (profile: SavedConnectionProfile) => (
      <ProfileNode
        key={profile.id}
        profile={profile}
        connection={connectionByProfileId.get(profile.id)}
        filter={filter}
        onTableOpen={onTableOpen}
        onProfileClick={handleProfileClick}
      />
    ),
    [connectionByProfileId, filter, onTableOpen, handleProfileClick]
  );

  // Recursive folder rendering: subfolders first, then direct profiles
  // (explorer convention). A collapsed ancestor unmounts its whole subtree.
  const renderFolder = useCallback(
    function renderFolderNode(node: FolderTreeNode, level: number): ReactNode {
      return (
        <FolderNode
          key={node.fullPath}
          name={node.name}
          fullPath={node.fullPath}
          level={level}
          expanded={!collapsedFolders.has(node.fullPath)}
          profileCount={countFolderProfiles(node)}
          onToggle={toggleFolder}
        >
          {node.subfolders.map((child) => renderFolderNode(child, level + 1))}
          {node.profiles.length > 0 && (
            <div style={{ paddingLeft: (level + 1) * FOLDER_INDENT_PX }}>
              {node.profiles.map(renderProfile)}
            </div>
          )}
        </FolderNode>
      );
    },
    [collapsedFolders, toggleFolder, renderProfile]
  );

  const handleConfirm = useCallback(async () => {
    if (!confirmingProfile) return;

    const attempt = ++attemptRef.current;
    setIsConnecting(true);
    try {
      const prepared = await createSavedConnection(
        confirmingProfile,
        connectionProfileProvider,
        addConnection
      ).prepare();
      if (attempt !== attemptRef.current) return;
      const result = await prepared.connect();
      if (attempt !== attemptRef.current) return;
      if (result.status === 'connected') applyConnectionMigration(result.replaced);
      reportResult(result);
      setConfirmingProfile(null);
    } catch (error) {
      if (attempt !== attemptRef.current) return;
      setConfirmingProfile(null);
      reportError(error);
    } finally {
      if (attempt === attemptRef.current) setIsConnecting(false);
    }
  }, [confirmingProfile, addConnection, reportResult, reportError]);

  const handleCancel = useCallback(() => {
    ++attemptRef.current;
    if (isConnecting) {
      reportResult({ status: 'cancelled' });
      cancelConnection();
      setIsConnecting(false);
    }
    setConfirmingProfile(null);
  }, [isConnecting, cancelConnection, reportResult]);

  return (
    <div className={styles.container}>
      <ErrorDetailDialog
        isOpen={connectionError !== null}
        title="接続できませんでした"
        errorMessage={connectionError ?? ''}
        onClose={dismissError}
      />
      {profileTree.folders.map((node) => renderFolder(node, 0))}
      {profileTree.rootProfiles.map(renderProfile)}

      {profileTree.folders.length === 0 && profileTree.rootProfiles.length === 0 && (
        <div className={styles.noConnection}>接続なし</div>
      )}

      {/* Connection confirmation dialog */}
      {confirmingProfile && (
        <DialogOverlay
          onClose={handleCancel}
          overlayClassName={styles.overlay}
          dialogClassName={`${styles.dialog} ${confirmingProfile.isProduction ? styles.productionDialog : ''}`}
        >
          <div className={styles.dialogHeader}>
            {confirmingProfile.isProduction && <span className={styles.warningIcon}>⚠</span>}
            <span>データベースに接続</span>
          </div>
          <div className={styles.dialogBody}>
            {confirmingProfile.isProduction ? (
              <p className={styles.warningText}>
                <strong>本番</strong>データベースに接続しようとしています。
                <br />
                続行しますか？
              </p>
            ) : (
              <p>
                <strong>{confirmingProfile.name}</strong>に接続しますか？
              </p>
            )}
            <div className={styles.profileDetails}>
              <div>サーバー: {confirmingProfile.server}</div>
              <div>データベース: {confirmingProfile.database}</div>
            </div>
          </div>
          <div className={styles.dialogActions}>
            <button type="button" className={styles.cancelButton} onClick={handleCancel}>
              {isConnecting ? '接続中止' : 'キャンセル'}
            </button>
            <button
              type="button"
              className={`${styles.connectButton} ${confirmingProfile.isProduction ? styles.productionButton : ''}`}
              onClick={handleConfirm}
              disabled={isConnecting}
            >
              {isConnecting ? '接続中...' : confirmingProfile.isProduction ? '本番に接続' : '接続'}
            </button>
          </div>
        </DialogOverlay>
      )}
    </div>
  );
}

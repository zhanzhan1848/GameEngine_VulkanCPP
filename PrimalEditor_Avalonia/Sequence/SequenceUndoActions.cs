using System;
using System.Collections.Generic;
using System.Linq;
using PrimalEditor_Avalonia.Common;

namespace PrimalEditor_Avalonia.Sequence;

/// <summary>
/// Sequence 轨道/关键帧编辑的 undo 动作（文档模型优先纪律：编辑器面板与
/// CLI 共用同一动作、同一 UndoRedo 栈，Ctrl+Z 全量可撤销）。动作只改
/// SequenceDocument；求值应用（ApplyTo+PushTransformsToNative）由播放/
/// 渲染驱动器负责，不在这里——seek/播放态不入 undo。
/// </summary>
public static class SequenceUndoActions
{
    public sealed class AddTrackAction : IUndoRedoAction
    {
        private readonly SequenceDocument _doc;
        private readonly SequenceTrack _track;

        public string Name => $"Sequence Add Track '{_track.Name}'";
        public AddTrackAction(SequenceDocument doc, SequenceTrack track) { _doc = doc; _track = track; }

        public void Undo() => _doc.Tracks.Remove(_track);
        public void Redo()
        {
            if (!_doc.Tracks.Contains(_track)) _doc.Tracks.Add(_track);
        }
    }

    public sealed class RemoveTrackAction : IUndoRedoAction
    {
        private readonly SequenceDocument _doc;
        private readonly SequenceTrack _track;
        private readonly int _index;

        public string Name => $"Sequence Remove Track '{_track.Name}'";
        public RemoveTrackAction(SequenceDocument doc, SequenceTrack track)
        {
            _doc = doc; _track = track; _index = doc.Tracks.IndexOf(track);
        }

        public void Undo()
        {
            if (_index >= 0 && !_doc.Tracks.Contains(_track))
                _doc.Tracks.Insert(Math.Min(_index, _doc.Tracks.Count), _track);
        }
        public void Redo() => _doc.Tracks.Remove(_track);
    }

    /// <summary>同帧替换型：Undo 恢复原 key，Redo 重新插入新 key。</summary>
    public sealed class AddKeyAction : IUndoRedoAction
    {
        private readonly TransformTrack _track;
        private readonly TransformKey _key;
        private TransformKey? _replaced;

        public string Name => "Sequence Add Key";
        public AddKeyAction(TransformTrack track, TransformKey key) { _track = track; _key = key; }

        public void Undo()
        {
            _track.Keys.Remove(_key);
            if (_replaced != null) InsertSorted(_replaced);
        }
        public void Redo()
        {
            _replaced = null;
            for (int i = 0; i < _track.Keys.Count; i++)
                if (_track.Keys[i].Frame == _key.Frame) { _replaced = _track.Keys[i]; _track.Keys[i] = _key; return; }
            InsertSorted(_key);
        }
        private void InsertSorted(TransformKey key)
        {
            for (int i = 0; i < _track.Keys.Count; i++)
                if (_track.Keys[i].Frame > key.Frame) { _track.Keys.Insert(i, key); return; }
            _track.Keys.Add(key);
        }
    }

    /// <summary>属性轨关键帧增改（sequence S1）——语义与 TransformKey 版一致。</summary>
    public sealed class AddPropertyKeyAction : IUndoRedoAction
    {
        private readonly PropertyTrack _track;
        private readonly PropertyKey _key;
        private PropertyKey? _replaced;

        public string Name => "Sequence Add Property Key";
        public AddPropertyKeyAction(PropertyTrack track, PropertyKey key) { _track = track; _key = key; }

        public void Undo()
        {
            _track.Keys.Remove(_key);
            if (_replaced != null) InsertSorted(_replaced);
        }
        public void Redo()
        {
            _replaced = null;
            for (int i = 0; i < _track.Keys.Count; i++)
                if (_track.Keys[i].Frame == _key.Frame) { _replaced = _track.Keys[i]; _track.Keys[i] = _key; return; }
            InsertSorted(_key);
        }
        private void InsertSorted(PropertyKey key)
        {
            for (int i = 0; i < _track.Keys.Count; i++)
                if (_track.Keys[i].Frame > key.Frame) { _track.Keys.Insert(i, key); return; }
            _track.Keys.Add(key);
        }
    }

    public sealed class RemoveKeyAction : IUndoRedoAction
    {
        private readonly TransformTrack _track;
        private readonly TransformKey _key;
        private readonly int _index;

        public string Name => "Sequence Remove Key";
        public RemoveKeyAction(TransformTrack track, TransformKey key)
        {
            _track = track; _key = key; _index = track.Keys.IndexOf(key);
        }

        public void Undo()
        {
            if (_index >= 0 && !_track.Keys.Contains(_key))
                _track.Keys.Insert(Math.Min(_index, _track.Keys.Count), _key);
        }
        public void Redo() => _track.Keys.Remove(_key);
    }

    /// <summary>属性轨关键帧删除（sequence S1）——语义与 TransformKey 版一致。</summary>
    public sealed class RemovePropertyKeyAction : IUndoRedoAction
    {
        private readonly PropertyTrack _track;
        private readonly PropertyKey _key;
        private readonly int _index;

        public string Name => "Sequence Remove Property Key";
        public RemovePropertyKeyAction(PropertyTrack track, PropertyKey key)
        {
            _track = track; _key = key; _index = track.Keys.IndexOf(key);
        }

        public void Undo()
        {
            if (_index >= 0 && !_track.Keys.Contains(_key))
                _track.Keys.Insert(Math.Min(_index, _track.Keys.Count), _key);
        }
        public void Redo() => _track.Keys.Remove(_key);
    }

    /// <summary>FK 关节轨关键帧增改（character-animation T2.2）——语义与
    /// TransformKey 版一致（同帧替换型、插入保序）。</summary>
    public sealed class AddFkKeyAction : IUndoRedoAction
    {
        private readonly FkTrack _track;
        private readonly FkKey _key;
        private FkKey? _replaced;

        public string Name => "Sequence Add FK Key";
        public AddFkKeyAction(FkTrack track, FkKey key) { _track = track; _key = key; }

        public void Undo()
        {
            _track.Keys.Remove(_key);
            if (_replaced != null) InsertSorted(_replaced);
        }
        public void Redo()
        {
            _replaced = null;
            for (int i = 0; i < _track.Keys.Count; i++)
                if (_track.Keys[i].Frame == _key.Frame) { _replaced = _track.Keys[i]; _track.Keys[i] = _key; return; }
            InsertSorted(_key);
        }
        private void InsertSorted(FkKey key)
        {
            for (int i = 0; i < _track.Keys.Count; i++)
                if (_track.Keys[i].Frame > key.Frame) { _track.Keys.Insert(i, key); return; }
            _track.Keys.Add(key);
        }
    }

    /// <summary>IK 目标轨关键帧增改（character-animation T2.2）。</summary>
    public sealed class AddIkKeyAction : IUndoRedoAction
    {
        private readonly IkTrack _track;
        private readonly IkKey _key;
        private IkKey? _replaced;

        public string Name => "Sequence Add IK Key";
        public AddIkKeyAction(IkTrack track, IkKey key) { _track = track; _key = key; }

        public void Undo()
        {
            _track.Keys.Remove(_key);
            if (_replaced != null) InsertSorted(_replaced);
        }
        public void Redo()
        {
            _replaced = null;
            for (int i = 0; i < _track.Keys.Count; i++)
                if (_track.Keys[i].Frame == _key.Frame) { _replaced = _track.Keys[i]; _track.Keys[i] = _key; return; }
            InsertSorted(_key);
        }
        private void InsertSorted(IkKey key)
        {
            for (int i = 0; i < _track.Keys.Count; i++)
                if (_track.Keys[i].Frame > key.Frame) { _track.Keys.Insert(i, key); return; }
            _track.Keys.Add(key);
        }
    }

    /// <summary>FK 关节轨关键帧删除（character-animation T2.2）。</summary>
    public sealed class RemoveFkKeyAction : IUndoRedoAction
    {
        private readonly FkTrack _track;
        private readonly FkKey _key;
        private readonly int _index;

        public string Name => "Sequence Remove FK Key";
        public RemoveFkKeyAction(FkTrack track, FkKey key)
        {
            _track = track; _key = key; _index = track.Keys.IndexOf(key);
        }

        public void Undo()
        {
            if (_index >= 0 && !_track.Keys.Contains(_key))
                _track.Keys.Insert(Math.Min(_index, _track.Keys.Count), _key);
        }
        public void Redo() => _track.Keys.Remove(_key);
    }

    /// <summary>IK 目标轨关键帧删除（character-animation T2.2）。</summary>
    public sealed class RemoveIkKeyAction : IUndoRedoAction
    {
        private readonly IkTrack _track;
        private readonly IkKey _key;
        private readonly int _index;

        public string Name => "Sequence Remove IK Key";
        public RemoveIkKeyAction(IkTrack track, IkKey key)
        {
            _track = track; _key = key; _index = track.Keys.IndexOf(key);
        }

        public void Undo()
        {
            if (_index >= 0 && !_track.Keys.Contains(_key))
                _track.Keys.Insert(Math.Min(_index, _track.Keys.Count), _key);
        }
        public void Redo() => _track.Keys.Remove(_key);
    }

    /// <summary>IK 目标拖拽移动（S2-T2.3e）：同帧键内容替换型——Undo 恢复
    /// 拖前目标，Redo 恢复拖后目标（AddIkKeyAction 的同帧替换对"移动"是
    /// no-op undo，专用动作持有拖前/拖后两份值）。</summary>
    public sealed class MoveIkKeyAction : IUndoRedoAction
    {
        private readonly IkTrack _track;
        private readonly int _frame;
        private readonly IkKey _original;
        private readonly IkKey _moved;

        public string Name => "Sequence Move IK Goal";
        public MoveIkKeyAction(IkTrack track, int frame, IkKey original, IkKey moved)
        {
            _track = track;
            _frame = frame;
            _original = original;
            _moved = moved;
        }

        public void Undo() => Apply(_original);
        public void Redo() => Apply(_moved);

        private void Apply(IkKey source)
        {
            var key = _track.Keys.FirstOrDefault(k => k.Frame == _frame);
            if (key == null)
            {
                key = new IkKey();
                // 同帧插入保序（与 AddIkKeyAction 一致）
                int at = _track.Keys.FindIndex(k => k.Frame > _frame);
                if (at < 0) _track.Keys.Add(key); else _track.Keys.Insert(at, key);
            }
            key.Frame = source.Frame;
            key.TargetPosition = (float[])source.TargetPosition.Clone();
            key.TargetRotationEuler = (float[])source.TargetRotationEuler.Clone();
            key.PolePosition = (float[])source.PolePosition.Clone();
            key.Weight = source.Weight;
            key.Interpolation = source.Interpolation;
            key.InHandle = source.InHandle;
            key.OutHandle = source.OutHandle;
        }
    }

    public sealed class AddShotAction : IUndoRedoAction
    {
        private readonly CameraCutTrack _track;
        private readonly CameraShot _shot;

        public string Name => "Sequence Add Camera Shot";
        public AddShotAction(CameraCutTrack track, CameraShot shot) { _track = track; _shot = shot; }

        public void Undo() => _track.Shots.Remove(_shot);
        public void Redo()
        {
            if (!_track.Shots.Contains(_shot)) _track.Shots.Add(_shot);
        }
    }

    public sealed class RemoveShotAction : IUndoRedoAction
    {
        private readonly CameraCutTrack _track;
        private readonly CameraShot _shot;

        public string Name => "Sequence Remove Camera Shot";
        public RemoveShotAction(CameraCutTrack track, CameraShot shot) { _track = track; _shot = shot; }

        public void Undo()
        {
            if (!_track.Shots.Contains(_shot)) _track.Shots.Add(_shot);
        }
        public void Redo() => _track.Shots.Remove(_shot);
    }
}

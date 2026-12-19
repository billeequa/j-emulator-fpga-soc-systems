"""Transactional agent edits using the same Project operations as the browser/CLI."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import tempfile

from .project import Project, ValidationError, manifest_path
from .agent_graph import diagnose, differences, executable_identity, layout

class EditError(ValidationError):
    def __init__(self,message,diagnostics,code="BATCH_FAILED"):
        super().__init__(message)
        self.diagnostics=diagnostics
        self.code=code

def _attach(project,source,dest):
    p=Path(dest)
    if p.is_absolute() or ".." in p.parts or not p.parts or p.parts[0] not in ("src","experiments","layouts","targets","components"):
        raise ValidationError("Attachment must be a new authored file under src, experiments, layouts, targets or components")
    out=project.root/p
    if not out.resolve().is_relative_to(project.root.resolve()) or out.exists():raise ValidationError(f"Attachment destination exists or escapes project: {dest}")
    if not source.is_file():raise ValidationError(f"Missing attachment {source}")
    out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,out)

def _perform(p,op,base):
    if not isinstance(op,dict):raise ValidationError("Operation must be an object")
    key=op["op"];params=op.get("params",{})
    if not isinstance(params,dict):raise ValidationError("params must be an object")
    if key=="add":p.add(op["kind"],op["id"],**params)
    elif key=="edit":p.edit(op["id"],**params)
    elif key=="import":p.import_source(op["kind"],op["id"],base/op["source"],**params)
    elif key=="attach":_attach(p,base/op["source"],op["destination"])
    elif key=="remove":p.remove(op["id"])
    elif key=="connect":p.connect(op["from"],op["to"])
    elif key=="disconnect":p.disconnect(op["to"])
    elif key=="device":p.add_device(op["id"],op["profile"])
    elif key=="retarget":p.retarget(op["id"],op["profile"])
    elif key=="bus":p.add_bus(op["id"],op.get("latency","10ns"))
    elif key=="map":p.map_register(op["bus"],op["address"],op["node"],op.get("access","rw"))
    elif key=="group":p.group(op["id"],op["members"])
    elif key=="layout":layout(p)
    else:raise ValidationError(f"Unknown operation {key!r}")

def apply(path,definition,*,base=None,create=None,dry_run=False,draft=False,policy=None,full=False):
    """Stage source-producing edits, validate once and publish one manifest revision.

    Imported files never overwrite existing ones. Ordinary configuration-only batches
    use an in-memory copy; failed/dry-run batches do not publish authored files.
    """
    if not isinstance(definition,dict) or definition.get("schema",1)!=1:raise ValidationError("Expected batch schema 1")
    ops=definition.get("operations")
    if not isinstance(ops,list) or not 1<=len(ops)<=10000:raise ValidationError("Batch must contain 1..10000 operations")
    dest=manifest_path(path);creating=create is not None
    if creating:
        if dest.name!="project.json" or dest.parent.exists():raise ValidationError("Create requires a new project folder")
        original=Project.new(dest,create);snapshot=None
    else:
        snapshot=dest.read_bytes();original=Project(dest,json.loads(snapshot))
    expected=definition.get("expected_revision",original.data["revision"])
    if type(expected)!=int or expected!=original.data["revision"]:raise EditError("Project revision mismatch",[{"code":"STALE_REVISION","expected":expected,"actual":original.data["revision"]}],"STALE_REVISION")
    base=Path(base or Path.cwd()).resolve()
    file_ops=creating or any(isinstance(o,dict) and o.get("op") in ("import","attach","group") for o in ops)
    ancestor=dest.parent.parent
    while not ancestor.exists():ancestor=ancestor.parent
    with tempfile.TemporaryDirectory(prefix=".jem-edit-",dir=ancestor if file_ops else None) if file_ops else nullcontext() as tmp:
        staged=Project(Path(tmp)/"project.json",original.data) if file_ops else Project(dest,original.data)
        existing=set()
        if file_ops and not creating:
            for name in ("src","components","targets","experiments","layouts"):
                source=original.root/name
                if source.is_dir():
                    if any(f.is_symlink() for f in source.rglob("*")):raise ValidationError("Batch staging does not follow project symlinks")
                    shutil.copytree(source,staged.root/name,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
            for source,src in original.referenced_sources():
                target=staged.root/source
                if not target.resolve().is_relative_to(staged.root):raise ValidationError("Source path escapes staging")
                if not target.exists():
                    target.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(src,target)
            existing={f.relative_to(staged.root) for f in staged.root.rglob("*") if f.is_file()}
        for index,op in enumerate(ops):
            try:_perform(staged,op,base)
            except (ValueError,KeyError,TypeError,OSError,AttributeError) as e:
                raise EditError(f"Operation {index} failed: {e}",[{"code":"OPERATION_FAILED","index":index,"operation":op,"message":str(e)}]) from None
        validation=diagnose(staged,policy)
        if not validation["valid"] and not draft:
            raise EditError("Batch validation failed; project unchanged",validation["diagnostics"],"VALIDATION_FAILED")
        delta=differences(original,staged)
        added_files=sorted(f.relative_to(staged.root) for f in staged.root.rglob("*") if f.is_file() and f.relative_to(staged.root) not in existing) if file_ops else []
        exec_before=executable_identity(original)["executable_identity"]
        exec_after=executable_identity(staged)["executable_identity"]
        result={"applied":not dry_run,"dry_run":dry_run,"operations":len(ops),"revision_before":original.data["revision"],
                "revision_after":original.data["revision"]+(not dry_run),"executable_changed":exec_before!=exec_after,
                "changes":delta,"files_added":[f.as_posix() for f in added_files],"validation":validation}
        if not dry_run:
            if creating:
                if dest.parent.exists():raise EditError("Project appeared during batch",[{"code":"STALE_PROJECT"}])
                staged.save();dest.parent.parent.mkdir(parents=True,exist_ok=True);os.rename(staged.root,dest.parent)
            else:
                if dest.read_bytes()!=snapshot:raise EditError("Project changed during batch",[{"code":"STALE_REVISION"}],"STALE_REVISION")
                published=[]
                try:
                    for rel in added_files:
                        target=original.root/rel
                        if not target.resolve().is_relative_to(original.root.resolve()):raise ValidationError("Staged file escapes destination")
                        target.parent.mkdir(parents=True,exist_ok=True)
                        with target.open("xb") as f:
                            published.append(target);f.write((staged.root/rel).read_bytes())
                    if dest.read_bytes()!=snapshot:raise EditError("Project changed during batch",[{"code":"STALE_REVISION"}],"STALE_REVISION")
                    committed=Project(dest,staged.data);committed.save();staged.data=committed.data
                except BaseException:
                    for f in published:f.unlink(missing_ok=True)
                    raise
        if full:result["project"]=staged.data
        return result


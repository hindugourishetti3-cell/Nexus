
from flask import (
    Blueprint, render_template, request, redirect, url_for,
    current_app, send_from_directory, abort
)
import markdown
import bleach
import re
import html
import os
import uuid
from werkzeug.utils import secure_filename
from .models import Workspace, Page, PageVersion, Attachment,Tag

from flask_login import login_required, current_user
from sqlalchemy import func

from .database import db

workspace = Blueprint("workspace", __name__)


# Retrieve only the logged-in user's workspace
def get_owned_workspace(workspace_id):
    return Workspace.query.filter_by(
        id=workspace_id,
        owner_id=current_user.id
    ).first_or_404()


# Retrieve only pages belonging to the logged-in user
def get_owned_page(page_id):
    return Page.query.join(
        Workspace,
        Page.workspace_id == Workspace.id
    ).filter(
        Page.id == page_id,
        Workspace.owner_id == current_user.id
    ).first_or_404()
def update_page_tags(page, tag_text):
    tag_names = {
        name.strip().lower()
        for name in tag_text.split(",")
        if name.strip()
    }

    tags = []

    for name in tag_names:
        tag = Tag.query.filter_by(
            name=name,
            owner_id=current_user.id
        ).first()

        if not tag:
            tag = Tag(
                name=name,
                owner_id=current_user.id
            )
            db.session.add(tag)

        tags.append(tag)

    page.tags = tags

# Convert [[Page Title]] into clickable internal links
def render_internal_links(content, workspace_id):
    pattern = re.compile(r"\[\[\s*(.*?)\s*\]\]")

    def replace_link(match):
        title = match.group(1).strip()

        if not title:
            return html.escape(match.group(0))

        target_page = Page.query.filter(
            Page.workspace_id == workspace_id,
            func.lower(Page.title) == title.lower()
        ).first()

        if target_page:
            link = url_for(
                "workspace.view_page",
                page_id=target_page.id
            )

            return (
                f'<a href="{link}">'
                f'{html.escape(target_page.title)}</a>'
            )

        return html.escape(match.group(0))

    return pattern.sub(replace_link, content or "")


# Find pages that link to the current page
def get_backlinks(page):
    candidate_pages = Page.query.filter(
        Page.workspace_id == page.workspace_id,
        Page.id != page.id
    ).all()

    pattern = re.compile(
        r"\[\[\s*" + re.escape(page.title) + r"\s*\]\]",
        re.IGNORECASE
    )

    return [
        candidate
        for candidate in candidate_pages
        if pattern.search(candidate.content or "")
    ]

# Display all workspaces
@workspace.route("/workspaces")
@login_required
def workspaces():
    user_workspaces = Workspace.query.filter_by(
        owner_id=current_user.id
    ).all()

    return render_template(
        "workspaces.html",
        workspaces=user_workspaces
    )


# Create a workspace
@workspace.route("/workspace/create", methods=["GET", "POST"])
@login_required
def create_workspace():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()

        if not name:
            return render_template("create_workspace.html")

        new_workspace = Workspace(
            name=name,
            description=description,
            owner_id=current_user.id
        )

        db.session.add(new_workspace)
        db.session.commit()

        return redirect(url_for("workspace.workspaces"))

    return render_template("create_workspace.html")


# Display workspace and its main pages
@workspace.route("/workspace/<int:workspace_id>")
@login_required
def workspace_detail(workspace_id):
    selected_workspace = get_owned_workspace(workspace_id)

    pages = Page.query.filter_by(
        workspace_id=selected_workspace.id,
        parent_id=None
    ).all()

    return render_template(
        "workspace_detail.html",
        workspace=selected_workspace,
        pages=pages
    )


# Knowledge Graph
@workspace.route("/workspace/<int:workspace_id>/graph")
@login_required
def knowledge_graph(workspace_id):
    selected_workspace = get_owned_workspace(workspace_id)

    # Fetch every page, including nested pages
    pages = Page.query.filter_by(
        workspace_id=selected_workspace.id
    ).order_by(Page.id.asc()).all()

    # Map page titles to their corresponding pages
    pages_by_title = {}

    for page in pages:
        pages_by_title.setdefault(page.title.strip().casefold(), page)

    # Prepare graph nodes
    graph_nodes = [
        {
            "id": page.id,
            "label": page.title,
            "url": url_for(
                "workspace.view_page",
                page_id=page.id
            )
        }
        for page in pages
    ]

    # Prepare connections between pages
    graph_edges = []
    existing_edges = set()

    pattern = re.compile(r"\[\[\s*(.*?)\s*\]\]")

    for source_page in pages:
        matches = pattern.finditer(source_page.content or "")

        for match in matches:
            title = match.group(1).strip().casefold()

            target_page = pages_by_title.get(title)

            if target_page and target_page.id != source_page.id:
                edge = (source_page.id, target_page.id)

                if edge not in existing_edges:
                    existing_edges.add(edge)

                    graph_edges.append({
                        "from": source_page.id,
                        "to": target_page.id
                    })

    return render_template(
        "knowledge_graph.html",
        workspace=selected_workspace,
        graph_nodes=graph_nodes,
        graph_edges=graph_edges
    )

# Create a main page inside a workspace
@workspace.route(
    "/workspace/<int:workspace_id>/page/create",
    methods=["GET", "POST"]
)
@login_required
def create_page(workspace_id):
    selected_workspace = get_owned_workspace(workspace_id)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "")

        if not title:
            return render_template(
                "create_page.html",
                workspace=selected_workspace
            )

        new_page = Page(
            title=title,
            content=content,
            workspace_id=selected_workspace.id,
            parent_id=None
        )

        db.session.add(new_page)
        update_page_tags(new_page, request.form.get("tags", ""))
        db.session.commit()

        return redirect(
            url_for(
                "workspace.workspace_detail",
                workspace_id=selected_workspace.id
            )
        )

    return render_template(
        "create_page.html",
        workspace=selected_workspace
    )


# Create a child page inside an existing page
@workspace.route(
    "/page/<int:page_id>/child/create",
    methods=["GET", "POST"]
)
@login_required
def create_child_page(page_id):
    parent_page = get_owned_page(page_id)

    selected_workspace = get_owned_workspace(
        parent_page.workspace_id
    )

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "")

        if not title:
            return render_template(
                "create_page.html",
                workspace=selected_workspace,
                parent_page=parent_page
            )

        new_page = Page(
            title=title,
            content=content,
            workspace_id=selected_workspace.id,
            parent_id=parent_page.id
        )

        db.session.add(new_page)
        update_page_tags(new_page, request.form.get("tags", ""))
        db.session.commit()

        return redirect(
            url_for(
                "workspace.view_page",
                page_id=parent_page.id
            )
        )

    return render_template(
        "create_page.html",
        workspace=selected_workspace,
        parent_page=parent_page
    )


# View a page
@workspace.route("/page/<int:page_id>")
@login_required
def view_page(page_id):
    page = get_owned_page(page_id)

    # Convert internal links before Markdown rendering
    linked_content = render_internal_links(
        page.content,
        page.workspace_id
    )

    raw_html = markdown.markdown(
        linked_content,
        extensions=["fenced_code", "tables"]
    )

    allowed_tags = [
        "p", "br", "strong", "em", "del",
        "h1", "h2", "h3", "h4", "h5", "h6",
        "ul", "ol", "li", "blockquote",
        "pre", "code",
        "table", "thead", "tbody", "tr", "th", "td",
        "a", "hr"
    ]

    allowed_attributes = {
        "a": ["href", "title"],
        "code": ["class"],
        "pre": ["class"]
    }

    rendered_content = bleach.clean(
        raw_html,
        tags=allowed_tags,
        attributes=allowed_attributes,
        protocols=["http", "https", "mailto"],
        strip=True
    )

    backlinks = get_backlinks(page)

    return render_template(
        "page.html",
        page=page,
        rendered_content=rendered_content,
        child_pages=page.children,
        backlinks=backlinks
    )


@workspace.route("/page/<int:page_id>/edit", methods=["GET", "POST"])
@login_required
def edit_page(page_id):
    page = get_owned_page(page_id)
    selected_workspace = get_owned_workspace(page.workspace_id)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "")

        if not title:
            return render_template(
                "create_page.html",
                page=page,
                workspace=selected_workspace
            )

        # Save the previous version before updating
        old_version = PageVersion(
            page_id=page.id,
            title=page.title,
            content=page.content or ""
        )

        db.session.add(old_version)

        page.title = title
        page.content = content
        update_page_tags(page, request.form.get("tags", ""))

        db.session.commit()

        return redirect(url_for("workspace.view_page", page_id=page.id))

    return render_template(
        "create_page.html",
        page=page,
        workspace=selected_workspace
    )

# Collect attachment file paths from a page and all its subpages
def get_attachment_file_paths(page):
    file_paths = []

    for attachment in page.attachments:
        file_paths.append(
            os.path.join(
                current_app.config["UPLOAD_FOLDER"],
                attachment.stored_filename
            )
        )

    for child in page.children:
        file_paths.extend(get_attachment_file_paths(child))

    return file_paths


# Remove physical attachment files
def remove_attachment_files(file_paths):
    for file_path in file_paths:
        if os.path.isfile(file_path):
            os.remove(file_path)

# Delete a page, its nested children, and their attachment files
@workspace.route("/page/<int:page_id>/delete", methods=["POST"])
@login_required
def delete_page(page_id):
    page = get_owned_page(page_id)

    workspace_id = page.workspace_id

    file_paths = get_attachment_file_paths(page)

    db.session.delete(page)
    db.session.commit()

    remove_attachment_files(file_paths)

    return redirect(
        url_for(
            "workspace.workspace_detail",
            workspace_id=workspace_id
        )
    )


# Edit a workspace
@workspace.route(
    "/workspace/<int:workspace_id>/edit",
    methods=["GET", "POST"]
)
@login_required
def edit_workspace(workspace_id):
    selected_workspace = get_owned_workspace(workspace_id)

    if request.method == "POST":
        name = request.form.get("name", "").strip()

        if not name:
            return render_template(
                "edit_workspace.html",
                workspace=selected_workspace
            )

        selected_workspace.name = name
        selected_workspace.description = request.form.get(
            "description", ""
        ).strip()

        db.session.commit()

        return redirect(
            url_for(
                "workspace.workspace_detail",
                workspace_id=selected_workspace.id
            )
        )

    return render_template(
        "edit_workspace.html",
        workspace=selected_workspace
    )



# Delete a workspace, its pages, subpages, and attachment files
@workspace.route(
    "/workspace/<int:workspace_id>/delete",
    methods=["POST"]
)
@login_required
def delete_workspace(workspace_id):
    selected_workspace = get_owned_workspace(workspace_id)
    workspace_id = selected_workspace.id

    # Fetch every page belonging to this workspace
    all_pages = Page.query.filter_by(
        workspace_id=workspace_id
    ).all()

    # Collect attachment paths before deleting pages
    file_paths = []

    for page in all_pages:
        for attachment in page.attachments:
            file_paths.append(
                os.path.join(
                    current_app.config["UPLOAD_FOLDER"],
                    attachment.stored_filename
                )
            )

    # Delete every page, including nested pages
    for page in all_pages:
        db.session.delete(page)

    db.session.flush()

    # Delete the workspace after its pages
    db.session.delete(selected_workspace)
    db.session.commit()

    # Remove uploaded files from storage
    remove_attachment_files(file_paths)

    return redirect(url_for("workspace.workspaces"))


# Search the current user's content
@workspace.route("/search")
@login_required
def search():
    query = request.args.get("q", "").strip()

    workspaces = []
    pages = []

    if query:
        workspaces = Workspace.query.filter(
            Workspace.owner_id == current_user.id,
            (
                Workspace.name.ilike(f"%{query}%") |
                Workspace.description.ilike(f"%{query}%")
            )
        ).all()

        pages = Page.query.join(
            Workspace,
            Page.workspace_id == Workspace.id
        ).filter(
            Workspace.owner_id == current_user.id,
            (
                Page.title.ilike(f"%{query}%") |
                Page.content.ilike(f"%{query}%")
            )
        ).all()

    return render_template(
        "search.html",
        query=query,
        workspaces=workspaces,
        pages=pages
    )
@workspace.route("/page/<int:page_id>/history")
@login_required
def page_history(page_id):
    page = get_owned_page(page_id)

    versions = PageVersion.query.filter_by(
        page_id=page.id
    ).order_by(PageVersion.created_at.desc()).all()

    return render_template(
        "page_history.html",
        page=page,
        versions=versions
    )


@workspace.route("/page/<int:page_id>/history/<int:version_id>")
@login_required
def view_version(page_id, version_id):
    page = get_owned_page(page_id)

    version = PageVersion.query.filter_by(
        id=version_id,
        page_id=page.id
    ).first_or_404()

    return render_template(
        "view_version.html",
        page=page,
        version=version
    )


@workspace.route(
    "/page/<int:page_id>/history/<int:version_id>/restore",
    methods=["POST"]
)
@login_required
def restore_version(page_id, version_id):
    page = get_owned_page(page_id)

    version = PageVersion.query.filter_by(
        id=version_id,
        page_id=page.id
    ).first_or_404()

    # Save current content before restoring
    current_version = PageVersion(
        page_id=page.id,
        title=page.title,
        content=page.content or ""
    )

    db.session.add(current_version)

    page.title = version.title
    page.content = version.content

    db.session.commit()

    return redirect(url_for("workspace.view_page", page_id=page.id))

# Allowed attachment file types
ALLOWED_EXTENSIONS = {
    "pdf", "png", "jpg", "jpeg", "gif", "webp",
    "txt", "md", "csv", "json",
    "py", "js", "html", "css", "java", "sql"
}


def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


# Upload an attachment to a page
@workspace.route(
    "/page/<int:page_id>/attachments/upload",
    methods=["POST"]
)
@login_required
def upload_attachment(page_id):
    page = get_owned_page(page_id)

    uploaded_file = request.files.get("file")

    if not uploaded_file or not uploaded_file.filename:
        abort(400, description="Please select a file.")

    original_filename = secure_filename(uploaded_file.filename)

    if not original_filename or not allowed_file(original_filename):
        abort(400, description="This file type is not allowed.")

    extension = original_filename.rsplit(".", 1)[1].lower()
    stored_filename = f"{uuid.uuid4().hex}.{extension}"

    upload_folder = current_app.config["UPLOAD_FOLDER"]
    os.makedirs(upload_folder, exist_ok=True)

    file_path = os.path.join(upload_folder, stored_filename)

    uploaded_file.save(file_path)

    attachment = Attachment(
        original_filename=original_filename,
        stored_filename=stored_filename,
        page_id=page.id
    )

    try:
        db.session.add(attachment)
        db.session.commit()
    except Exception:
        db.session.rollback()
        if os.path.exists(file_path):
            os.remove(file_path)
        raise

    return redirect(url_for("workspace.view_page", page_id=page.id))


# Download an attachment
@workspace.route(
    "/page/<int:page_id>/attachments/<int:attachment_id>/download"
)
@login_required
def download_attachment(page_id, attachment_id):
    page = get_owned_page(page_id)

    attachment = Attachment.query.filter_by(
        id=attachment_id,
        page_id=page.id
    ).first_or_404()

    return send_from_directory(
        current_app.config["UPLOAD_FOLDER"],
        attachment.stored_filename,
        as_attachment=True,
        download_name=attachment.original_filename
    )


# Delete an attachment
@workspace.route(
    "/page/<int:page_id>/attachments/<int:attachment_id>/delete",
    methods=["POST"]
)
@login_required
def delete_attachment(page_id, attachment_id):
    page = get_owned_page(page_id)

    attachment = Attachment.query.filter_by(
        id=attachment_id,
        page_id=page.id
    ).first_or_404()

    file_path = os.path.join(
        current_app.config["UPLOAD_FOLDER"],
        attachment.stored_filename
    )

    db.session.delete(attachment)
    db.session.commit()

    if os.path.isfile(file_path):
        os.remove(file_path)

    return redirect(url_for("workspace.view_page", page_id=page.id))


@workspace.route("/tags/<int:tag_id>")
@login_required
def view_tag(tag_id):
    tag = Tag.query.filter_by(
        id=tag_id,
        owner_id=current_user.id
    ).first_or_404()

    pages = (
        Page.query
        .join(Workspace, Page.workspace_id == Workspace.id)
        .join(Page.tags)
        .filter(
            Tag.id == tag.id,
            Workspace.owner_id == current_user.id
        )
        .all()
    )

    return render_template(
        "tag_results.html",
        tag=tag,
        pages=pages
    )

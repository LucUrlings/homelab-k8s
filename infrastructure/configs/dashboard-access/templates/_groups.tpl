{{- define "aether.checkGroups" -}}
{{- $used := list "authentik admins" (lower (trim (required "Set the Jellyfin library group" .Values.nativeClients.jellyfin.fullLibraryGroup))) -}}
{{- range $clients := list .Values.nativeClients .Values.dashboards -}}
  {{- range $slug, $client := $clients -}}
    {{- $group := required (printf "%s needs its own admin group" $slug) $client.adminGroup -}}
    {{- if or (ne $group (trim $group)) (has (lower $group) $used) -}}
      {{- fail (printf "Choose a separate admin group for %s" $slug) -}}
    {{- end -}}
    {{- $used = append $used (lower $group) -}}
  {{- end -}}
{{- end -}}
{{- if ne (len $used) (len (uniq $used)) -}}
  {{- fail "The library group cannot be the Authentik administrator group" -}}
{{- end -}}
{{- end -}}

{{- define "aether.adminGroup" -}}
- model: authentik_core.group
  state: created
  identifiers:
    name: {{ .adminGroup | quote }}
  attrs:
    is_superuser: false
{{- end -}}

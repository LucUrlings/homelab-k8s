# Watchtower object storage

The [MinIO deployment](minio.yaml) requests one replica. Only sync it after provisioning and verifying the disk, license, console access and network policy. This creates a fresh store for new images. Older images will be unavailable until their objects are copied from the previous Watchtower store. Preserve the old keys and the database references. Do not run missing-object cleanup, bulk repair or re-downloads. The separate Images archive belongs to another service. Keep ingestion and recovery jobs stopped until the store and database have been checked.

[The local volume](objects.yaml) uses `/var/mnt/storage/watchtower-minio` on `aether-02`. Only MinIO mounts its `data` directory. The 1 TiB claim records nominal capacity. The XFS disk shares its actual free space and I/O with the library and Time Machine. A disk failure loses this single copy. Monitor free space and back up objects separately.

## Prepare once

Check [AIStor license requirements](https://docs.min.io/aistor/operations/licenses/) first. Keep MinIO stopped if you have no valid license. In the Aether vault, prepare two independent items. Keep generated credentials and license contents out of Git, shell history and logs.

| Item | Fields | Purpose |
| --- | --- | --- |
| `watchtower-minio` | `username`, `password`, `license` | Server administrator and full license file contents |
| `watchtower-s3` | `accessKey`, `secretKey` | New application user and independent password for one bucket |

Run these checks from the repository root with your Aether context.

```sh
talosctl -n 192.168.1.126 get volumestatus u-storage
talosctl -n 192.168.1.126 mounts | grep '/var/mnt/storage$'
talosctl -n 192.168.1.126 ls -l /var/mnt/storage
```

Confirm the 22 TB disk is ready, mounted at that path and has room for growth. If `watchtower-minio` already exists, stop and inspect it. The preparation job checks the writable XFS mount and its size, refuses existing paths and writes a marker outside the object store.

```sh
test "$(kubectl config current-context)" = admin@aether &&
kubectl create -f applications/watchtower/manual/prepare-objects.yaml &&
kubectl -n kube-system wait --for=condition=complete job/prepare-watchtower-objects --timeout=4m &&
kubectl -n kube-system logs job/prepare-watchtower-objects
```

## Bring up only MinIO

After preparing the disk, selectively sync the `watchtower-minio` ExternalSecret, the `watchtower-objects` PV and PVC, the `watchtower-minio` NetworkPolicy and both MinIO Services. Confirm the application and administrator secrets are ready and the claim is bound.

```sh
kubectl -n watchtower wait --for=condition=Ready externalsecret/watchtower-minio externalsecret/watchtower-s3 --timeout=3m
kubectl -n watchtower get pvc watchtower-objects
```

Verify Authentik redirects for the [console](https://minio.lucurlings.nl) before manually syncing only `Deployment/watchtower-minio`. The console proxy can reach port 9001. Watchtower uses the internal S3 endpoint on port 9000.

```sh
kubectl -n watchtower rollout status deployment/watchtower-minio --timeout=6m
```

1. Log in to [the console](https://minio.lucurlings.nl) through Authentik with `MinIO Admins` membership. Use the `watchtower-minio` administrator for initial setup.
2. In [Buckets](https://docs.min.io/aistor/administration/console/managing-objects/), create `watchtower-media`. Leave anonymous access disabled.
3. In [IAM Policies](https://docs.min.io/aistor/administration/console/security-and-access/), create `watchtower-media-app` with the JSON below. The application checks that the bucket exists. The administrator owns bucket creation.
4. In IAM Users, create a user with the exact `watchtower-s3/accessKey` as its username and `watchtower-s3/secretKey` as its password. Assign only `watchtower-media-app` and no groups. Check its effective permissions, then sign out.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetBucketLocation", "s3:ListBucket"],
      "Resource": ["arn:aws:s3:::watchtower-media"]
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
      "Resource": ["arn:aws:s3:::watchtower-media/*"]
    }
  ]
}
```

[The application secret](credentials.yaml) sets `watchtower-minio:9000`, bucket `watchtower-media` and `useSsl=false`. S3 traffic is unencrypted inside the cluster. Ingress permits the web and worker pods in this namespace on TCP 9000. Keep the API private. Verify a new test object can be stored and read using the scoped credentials before starting any image processing. Keep the worker off during recovery. Changing a vault field alone does not update the corresponding IAM user. Restart MinIO after rotating its root credentials or mounted license.

## Verify scoped S3 access

For an optional S3 API test, open a loopback tunnel on the Mac. The public console does not expose the S3 port.

```sh
kubectl -n watchtower port-forward --address 127.0.0.1 svc/watchtower-minio 19000:9000
```

In a different terminal, use the AWS CLI with the two application fields from `watchtower-s3`. Do not use the administrator account. The test writes, reads and removes only its own unique probe. It checks the S3 account via the tunnel. Verify the cross-node path separately from the web app before resuming the worker.

```sh
(
  set -euo pipefail
  unset AWS_SESSION_TOKEN AWS_PROFILE
  export AWS_DEFAULT_REGION=us-east-1 AWS_EC2_METADATA_DISABLED=true AWS_PAGER=""
  printf 'S3 application access key (hidden) '
  read -rs AWS_ACCESS_KEY_ID
  printf '\nS3 application secret (hidden) '
  read -rs AWS_SECRET_ACCESS_KEY
  printf '\n'
  test -n "$AWS_ACCESS_KEY_ID" && test -n "$AWS_SECRET_ACCESS_KEY" || exit 1
  export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
  url=http://127.0.0.1:19000
  probe=$(uuidgen)
  dest="s3://watchtower-media/_checks/$probe"
  aws --endpoint-url "$url" s3api head-bucket --bucket watchtower-media
  printf '%s' "$probe" | aws --endpoint-url "$url" s3 cp - "$dest" --only-show-errors
  actual=$(aws --endpoint-url "$url" s3 cp "$dest" - --only-show-errors)
  test "$actual" = "$probe"
  aws --endpoint-url "$url" s3 rm "$dest" --only-show-errors
  echo "Scoped S3 read and write passed."
)
```

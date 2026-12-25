## Docker Images

### EdgelessRT

```sh
docker build ./docker/ego --target release_develop -f docker/ego/edgelessrt.Dockerfile -t ppcelery/edgelessrt-dev:20221201
docker build ./docker/ego --target release_deploy -f docker/ego/edgelessrt.Dockerfile -t ppcelery/edgelessrt-deploy:20221201

docker push ppcelery/edgelessrt-dev:20221201
docker push ppcelery/edgelessrt-deploy:20221201
```

### Ego

```sh
docker build ./docker/ego --target dev -f docker/ego/ego.Dockerfile -t ppcelery/ego-dev:1.0.1-20221201
docker build ./docker/ego --target deploy -f docker/ego/ego.Dockerfile -t ppcelery/ego-deploy:1.0.1-20221201

docker push ppcelery/ego-dev:1.0.1-20221201
docker push ppcelery/ego-deploy:1.0.1-20221201

```
